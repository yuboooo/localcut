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
        public var audioBitrate: Int
        public init(codec: Codec, bitrate: Int, audioBitrate: Int = 256_000) {
            self.codec = codec; self.bitrate = bitrate; self.audioBitrate = audioBitrate
        }
        /// Sensible rates: ≈ 20 Mbps 1080p H.264, 16 Mbps 1080p HEVC, 100 Mbps 4K HEVC, 6 Mbps drafts.
        public static func auto(codec: Codec, size: CGSize, draft: Bool) -> Settings {
            let px = Double(size.width * size.height)
            let base = draft ? 6.0 : (codec == .hevc ? 16.0 : 20.0)
            let mbps = draft ? base : base * max(1, px / (1920 * 1080)) * (codec == .hevc && px > 4_000_000 ? 1.56 : 1)
            return Settings(codec: codec, bitrate: Int(mbps * 1_000_000))
        }
    }

    public static func export(_ film: FilmComposer.Built, size: CGSize, frameDuration: CMTime, settings: Settings,
                              to url: URL, progress: (@Sendable (Double) -> Void)? = nil) async throws {
        try? FileManager.default.removeItem(at: url)
        let comp = film.composition
        // one reader for the picture, one for the sound: with a single reader, a blocked audio pull can stall the
        // video output while the writer waits for audio to interleave (a deadlock on long, many-source films)
        let reader = try AVAssetReader(asset: comp), audioReader = try AVAssetReader(asset: comp)
        let duration = film.duration
        reader.timeRange = CMTimeRange(start: .zero, duration: CMTime(seconds: duration, preferredTimescale: 60000))
        audioReader.timeRange = reader.timeRange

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

        let aTracks = try await comp.loadTracks(withMediaType: .audio)
        var aOut: AVAssetReaderAudioMixOutput?
        if !aTracks.isEmpty {
            let o = AVAssetReaderAudioMixOutput(audioTracks: aTracks, audioSettings: [
                AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 48_000, AVNumberOfChannelsKey: 2,
                AVLinearPCMBitDepthKey: 32, AVLinearPCMIsFloatKey: true, AVLinearPCMIsNonInterleaved: false,
                AVLinearPCMIsBigEndianKey: false,
            ])
            o.audioMix = film.audioMix
            o.alwaysCopiesSampleData = false
            if audioReader.canAdd(o) { audioReader.add(o); aOut = o }
        }

        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true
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
        var aIn: AVAssetWriterInput?
        if aOut != nil {
            let i = AVAssetWriterInput(mediaType: .audio, outputSettings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48_000, AVNumberOfChannelsKey: 2,
                AVEncoderBitRateKey: settings.audioBitrate,
            ])
            i.expectsMediaDataInRealTime = false
            if writer.canAdd(i) { writer.add(i); aIn = i }
        }

        guard reader.startReading() else { throw EngineError.export("reader: \(reader.error?.localizedDescription ?? "failed")") }
        if aOut != nil, !audioReader.startReading() {
            throw EngineError.export("audio reader: \(audioReader.error?.localizedDescription ?? "failed")")
        }
        guard writer.startWriting() else { throw EngineError.export("writer: \(writer.error?.localizedDescription ?? "failed")") }
        writer.startSession(atSourceTime: .zero)

        final class Box: @unchecked Sendable { var lastReport = 0.0 }
        let box = Box()
        // AVFoundation's reader / writer objects are used from their own serial queues only
        struct IO: @unchecked Sendable { let vIn: AVAssetWriterInput, vOut: AVAssetReaderOutput, aIn: AVAssetWriterInput?, aOut: AVAssetReaderOutput? }
        let io = IO(vIn: vIn, vOut: vOut, aIn: aIn, aOut: aOut)
        let vq = DispatchQueue(label: "localcut.export.video"), aq = DispatchQueue(label: "localcut.export.audio")
        async let videoDone: Void = withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            io.vIn.requestMediaDataWhenReady(on: vq) {
                let vIn = io.vIn, vOut = io.vOut
                while vIn.isReadyForMoreMediaData {
                    guard let sb = vOut.copyNextSampleBuffer() else { vIn.markAsFinished(); c.resume(); return }
                    let t = CMSampleBufferGetPresentationTimeStamp(sb).seconds
                    if !vIn.append(sb) { vIn.markAsFinished(); c.resume(); return }
                    if duration > 0, t - box.lastReport > duration / 200 { box.lastReport = t; progress?(min(1, t / duration)) }
                }
            }
        }
        async let audioDone: Void = withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            guard let aIn = io.aIn, io.aOut != nil else { c.resume(); return }
            aIn.requestMediaDataWhenReady(on: aq) {
                let aIn = io.aIn!, aOut = io.aOut!
                while aIn.isReadyForMoreMediaData {
                    guard let sb = aOut.copyNextSampleBuffer() else { aIn.markAsFinished(); c.resume(); return }
                    if !aIn.append(sb) { aIn.markAsFinished(); c.resume(); return }
                }
            }
        }
        _ = await (videoDone, audioDone)
        for r in [reader, audioReader] where r.status == .failed {
            writer.cancelWriting(); throw EngineError.export("reading: \(r.error?.localizedDescription ?? "failed")")
        }
        await writer.finishWriting()
        if writer.status != .completed { throw EngineError.export("writing: \(writer.error?.localizedDescription ?? "failed")") }
        progress?(1)
    }
}
