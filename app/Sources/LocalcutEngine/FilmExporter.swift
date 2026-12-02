import AVFoundation
import VideoToolbox
import Foundation

/// Writes a built film to a file: the composition is read through its own video composition and audio mix — the
/// exact frames and sound the app previews — and encoded by VideoToolbox (H.264 8-bit or HEVC Main10) + AAC.
public enum FilmExporter {
    public enum Codec: String, Sendable { case h264, hevc }

    public struct Settings: Sendable {
        public var codec: Codec
        /// average bit rate, bits per second
        public var bitrate: Int
        public init(codec: Codec, bitrate: Int) { self.codec = codec; self.bitrate = bitrate }
        /// Sensible rates: ≈ 20 Mbps 1080p H.264, 16 Mbps 1080p HEVC, 100 Mbps 4K HEVC, 6 Mbps drafts.
        public static func auto(codec: Codec, size: CGSize, draft: Bool) -> Settings {
            let px = Double(size.width * size.height)
            let base = draft ? 6.0 : (codec == .hevc ? 16.0 : 20.0)
            let mbps = draft ? base : base * max(1, px / (1920 * 1080)) * (codec == .hevc && px > 4_000_000 ? 1.56 : 1)
            return Settings(codec: codec, bitrate: Int(mbps * 1_000_000))
        }
    }

    /// Picture first, then sound, then one file: the picture through an AVAssetReader (video composition) →
    /// AVAssetWriter (VideoToolbox); the sound as lossless PCM from the audio mix (or, if that reader stalls, AAC
    /// from an export session); both muxed without re-encoding. The loudness step encodes the sound once, to AAC.
    public static func export(_ film: FilmComposer.Built, size: CGSize, frameDuration: CMTime, settings: Settings,
                              to url: URL, progress: (@Sendable (Double) -> Void)? = nil,
                              stage: (@Sendable (String) -> Void)? = nil) async throws {
        try? FileManager.default.removeItem(at: url)
        let base = url.deletingPathExtension().path
        let videoURL = URL(fileURLWithPath: base + ".video.mp4")
        defer { for x in [".video.mp4", ".audio.wav", ".audio.m4a"] { try? FileManager.default.removeItem(atPath: base + x) } }
        let range = CMTimeRange(start: .zero, duration: CMTime(seconds: film.duration, preferredTimescale: 60000))
        let hasAudio = !(try await film.composition.loadTracks(withMediaType: .audio)).isEmpty

        try await writeVideo(film, size: size, frameDuration: frameDuration, settings: settings,
                             range: range, to: videoURL, progress: progress)
        stage?("sound")
        let audioURL = hasAudio ? try await writeAudio(film, range: range, base: base) : nil
        stage?("mux")
        try await mux(video: videoURL, audio: audioURL, to: url)
        progress?(1)
    }

    /// The mixed sound: lossless PCM when the reader behaves; AAC through an export session when it stalls.
    static func writeAudio(_ film: FilmComposer.Built, range: CMTimeRange, base: String) async throws -> URL? {
        let wav = URL(fileURLWithPath: base + ".audio.wav")
        if try await writeAudioPCM(film, range: range, to: wav) { return wav }
        try? FileManager.default.removeItem(at: wav)
        FileHandle.standardError.write("sound: the PCM reader stalled — using the AAC export instead\n".data(using: .utf8)!)
        let m4a = URL(fileURLWithPath: base + ".audio.m4a")
        _ = try await writeAudioAAC(film, range: range, to: m4a)
        return m4a
    }

    /// The mixed sound as 48 kHz float PCM (lossless), read on its own after the picture is done.
    static func writeAudioPCM(_ film: FilmComposer.Built, range: CMTimeRange, to url: URL) async throws -> Bool {
        try? FileManager.default.removeItem(at: url)
        let tracks = try await film.composition.loadTracks(withMediaType: .audio)
        guard !tracks.isEmpty else { return false }
        let reader = try AVAssetReader(asset: film.composition)
        reader.timeRange = range
        let fmt = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48_000, channels: 2, interleaved: true)!
        let out = AVAssetReaderAudioMixOutput(audioTracks: tracks, audioSettings: [
            AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 48_000, AVNumberOfChannelsKey: 2,
            AVLinearPCMBitDepthKey: 32, AVLinearPCMIsFloatKey: true, AVLinearPCMIsNonInterleaved: false,
            AVLinearPCMIsBigEndianKey: false])
        out.audioMix = film.audioMix
        out.alwaysCopiesSampleData = false
        guard reader.canAdd(out) else { throw EngineError.export("can't read the sound") }
        reader.add(out)
        guard reader.startReading() else { throw EngineError.export("sound: \(reader.error?.localizedDescription ?? "failed")") }
        let file = try AVAudioFile(forWriting: url, settings: fmt.settings, commonFormat: .pcmFormatFloat32, interleaved: true)
        final class State: @unchecked Sendable {
            let lock = NSLock(); var last = Date(); var done = false; var error: Error?
        }
        struct Work: @unchecked Sendable { let reader: AVAssetReader, out: AVAssetReaderOutput, file: AVAudioFile, fmt: AVAudioFormat }
        let st = State(), w = Work(reader: reader, out: out, file: file, fmt: fmt)
        Thread.detachNewThread {
            do {
                while let sb = w.out.copyNextSampleBuffer() {
                    st.lock.withLock { st.last = Date() }
                    let n = CMSampleBufferGetNumSamples(sb)
                    guard n > 0, let buf = AVAudioPCMBuffer(pcmFormat: w.fmt, frameCapacity: AVAudioFrameCount(n)) else { continue }
                    buf.frameLength = AVAudioFrameCount(n)
                    CMSampleBufferCopyPCMDataIntoAudioBufferList(sb, at: 0, frameCount: Int32(n), into: buf.mutableAudioBufferList)
                    try w.file.write(from: buf)
                }
            } catch { st.lock.withLock { st.error = error } }
            st.lock.withLock { st.done = true }
        }
        // AVAssetReaderAudioMixOutput can stall for good in copyNextSampleBuffer (seen ~1 in 8 long films):
        // give up after 15 s without a buffer; the caller then uses the export session instead
        while true {
            try await Task.sleep(for: .milliseconds(200))
            let (done, last, err) = st.lock.withLock { (st.done, st.last, st.error) }
            if done {
                if let err { throw err }
                if reader.status == .failed { throw EngineError.export("sound: \(reader.error?.localizedDescription ?? "failed")") }
                return true
            }
            // don't cancelReading() here: cancelling while the reader is blocked crashes inside AVFoundation.
            // The stuck thread is left alone (the CLI exits when the film is written).
            if Date().timeIntervalSince(last) > 15 { return false }
        }
    }

    static func writeAudioAAC(_ film: FilmComposer.Built, range: CMTimeRange, to url: URL) async throws -> Bool {
        try? FileManager.default.removeItem(at: url)
        guard let s = AVAssetExportSession(asset: film.composition, presetName: AVAssetExportPresetAppleM4A) else {
            throw EngineError.export("can't export the sound")
        }
        s.audioMix = film.audioMix
        s.timeRange = range
        try await s.export(to: url, as: .m4a)
        return true
    }

    static func mux(video: URL, audio: URL?, to url: URL) async throws {
        let comp = AVMutableComposition()
        let v = AVURLAsset(url: video)
        guard let vt = try await v.loadTracks(withMediaType: .video).first,
              let cv = comp.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)
        else { throw EngineError.export("the encoded picture is missing") }
        let dur = try await v.load(.duration)
        try cv.insertTimeRange(CMTimeRange(start: .zero, duration: dur), of: vt, at: .zero)
        if let audio {
            let a = AVURLAsset(url: audio)
            if let at = try await a.loadTracks(withMediaType: .audio).first,
               let ca = comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) {
                let ad = try await a.load(.duration)
                try ca.insertTimeRange(CMTimeRange(start: .zero, duration: min(ad, dur)), of: at, at: .zero)
            }
        }
        guard let s = AVAssetExportSession(asset: comp, presetName: AVAssetExportPresetPassthrough) else {
            throw EngineError.export("can't write the film")
        }
        s.shouldOptimizeForNetworkUse = true
        try await s.export(to: url, as: .mp4)
    }

    static func writeVideo(_ film: FilmComposer.Built, size: CGSize, frameDuration: CMTime, settings: Settings,
                           range: CMTimeRange, to url: URL, progress: (@Sendable (Double) -> Void)?) async throws {
        try? FileManager.default.removeItem(at: url)
        let comp = film.composition
        let reader = try AVAssetReader(asset: comp)
        let duration = film.duration
        reader.timeRange = range

        let tenBit = settings.codec == .hevc
        let vTracks = try await comp.loadTracks(withMediaType: .video)
        let vOut = AVAssetReaderVideoCompositionOutput(videoTracks: vTracks, videoSettings: [
            kCVPixelBufferPixelFormatTypeKey as String: tenBit ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
                                                               : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
            kCVPixelBufferIOSurfacePropertiesKey as String: [:] as [String: Any],
        ])
        vOut.videoComposition = film.videoComposition
        vOut.alwaysCopiesSampleData = false
        guard reader.canAdd(vOut) else { throw EngineError.export("can't read the video composition") }
        reader.add(vOut)

        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        var compression: [String: Any] = [
            AVVideoAverageBitRateKey: settings.bitrate,
            AVVideoExpectedSourceFrameRateKey: Int((1 / frameDuration.seconds).rounded()),
            AVVideoMaxKeyFrameIntervalDurationKey: 2,
            AVVideoAllowFrameReorderingKey: true,
        ]
        if settings.codec == .hevc { compression[AVVideoProfileLevelKey] = kVTProfileLevel_HEVC_Main10_AutoLevel as String }
        else { compression[AVVideoProfileLevelKey] = AVVideoProfileLevelH264HighAutoLevel }
        let vIn = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: settings.codec == .hevc ? AVVideoCodecType.hevc : AVVideoCodecType.h264,
            AVVideoWidthKey: Int(size.width), AVVideoHeightKey: Int(size.height),
            AVVideoCompressionPropertiesKey: compression,
            AVVideoColorPropertiesKey: [
                AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
                AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
                AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
            ],
        ])
        vIn.expectsMediaDataInRealTime = false
        guard writer.canAdd(vIn) else { throw EngineError.export("can't encode \(settings.codec.rawValue) at \(Int(size.width))×\(Int(size.height))") }
        writer.add(vIn)

        guard reader.startReading() else { throw EngineError.export("reader: \(reader.error?.localizedDescription ?? "failed")") }
        guard writer.startWriting() else { throw EngineError.export("writer: \(writer.error?.localizedDescription ?? "failed")") }
        writer.startSession(atSourceTime: .zero)

        final class Box: @unchecked Sendable { var lastReport = 0.0 }
        let box = Box()
        // AVFoundation's reader / writer objects are used from their own serial queue only
        struct IO: @unchecked Sendable { let vIn: AVAssetWriterInput, vOut: AVAssetReaderOutput }
        let io = IO(vIn: vIn, vOut: vOut)
        let vq = DispatchQueue(label: "localcut.export.video")
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            io.vIn.requestMediaDataWhenReady(on: vq) {
                let vIn = io.vIn, vOut = io.vOut
                while vIn.isReadyForMoreMediaData {
                    guard let sb = vOut.copyNextSampleBuffer() else { vIn.markAsFinished(); c.resume(); return }
                    let t = CMSampleBufferGetPresentationTimeStamp(sb).seconds
                    if !vIn.append(sb) { vIn.markAsFinished(); c.resume(); return }
                    if duration > 0, t - box.lastReport > duration / 200 { box.lastReport = t; progress?(min(0.99, t / duration)) }
                }
            }
        }
        if reader.status == .failed {
            writer.cancelWriting(); throw EngineError.export("reading: \(reader.error?.localizedDescription ?? "failed")")
        }
        await writer.finishWriting()
        if writer.status != .completed { throw EngineError.export("writing: \(writer.error?.localizedDescription ?? "failed")") }
    }
}
