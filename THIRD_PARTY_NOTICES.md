# Third-party notices

localcut is licensed under the GNU General Public License, version 3 only (`LICENSE`). Some of its code comes
from, and the Mac app ships with, the works below; their licenses apply to those parts and are reproduced in full.
Dependencies the user installs separately (Python packages, FFmpeg via Homebrew) and models downloaded at run time
keep their own licenses — see "Credits" in README.md.

## video-use — origin of parts of this codebase

<https://github.com/browser-use/video-use> (MIT). Several modules, the render-argument tests and parts of the
agent skill were copied from it and then modified; README.md → "Taken from video-use" lists which.

```
MIT License

Copyright (c) 2026 Browser Use

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## SwiftTerm — the terminal in the Mac app's agent panel

<https://github.com/migueldeicaza/SwiftTerm> (MIT), compiled into `localcut.app`.

```
Copyright (c) 2019-2026 Miguel de Icaza (https://github.com/migueldeicaza)
Copyright (c) 2017-2019, The xterm.js authors (https://github.com/xtermjs/xterm.js)
Copyright (c) 2014-2016, SourceLair Private Company (https://www.sourcelair.com)
Copyright (c) 2012-2013, Christopher Jeffrey (https://github.com/chjj/)
Copyright (c) 2016 Ryan L McIntyre (Powerline Extra Symbols flame silhouette, https://github.com/ryanoasis/powerline-extra-symbols)

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

## Packaged Mac builds

[Sparkle](https://sparkle-project.org/) 2.11.0 provides automatic updates. Its full license and acknowledgements are in Contents/Resources/Sparkle-LICENSE.txt. The app includes CPython 3.12.12 and its standard library under the Python Software Foundation license (see Contents/Resources/python). Third-party Python distributions are listed with versions and hashes in packaging/requirements.lock. Their supplied license files and metadata live alongside them under python/lib/python3.12/site-packages. Agents and model weights are installed separately.

## FFmpeg in packaged builds

The [Homebrew ffmpeg-full](https://formulae.brew.sh/formula/ffmpeg-full) build of [FFmpeg](https://ffmpeg.org/) (GPL-3.0-or-later) includes ffmpeg, ffprobe and ffplay. LocalCut relocates and signs the executables and their shared libraries. See Contents/Resources/FFmpeg/packages.json for the exact components, versions, declared licenses and source locations. Each component directory contains Homebrew build instructions, SPDX metadata and upstream notices supplied with the formula. Third-party rights remain separate from LocalCut commercial licensing.
