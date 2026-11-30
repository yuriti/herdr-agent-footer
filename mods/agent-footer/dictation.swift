import AVFoundation
import Darwin
import Foundation
import Speech

// Apple recognition language: data/agent-footer/language (e.g. "ru-RU", "en-US"), else the system's.
private let dictationLocale: Locale = {
    let home = ProcessInfo.processInfo.environment["HERDR_APP_HOME"] ?? (NSHomeDirectory() + "/.config/herdr-app")
    let text = (try? String(contentsOfFile: home + "/data/agent-footer/language", encoding: .utf8)) ?? ""
    let id = text.trimmingCharacters(in: .whitespacesAndNewlines)
    return id.isEmpty ? Locale.current : Locale(identifier: id)
}()

private struct DictationResult: Encodable {
    let text: String
}

private enum DictationError: LocalizedError {
    case usage
    case languageUnavailable
    case microphoneDenied
    case microphoneUnavailable
    case recordingInterrupted
    case recordingLimit
    case audioFormatUnavailable
    case audioBufferOverflow

    var errorDescription: String? {
        switch self {
        case .usage:
            "Usage: agent-footer-dictation record <dir>, transcribe <audio file> or stream-file <audio file> <dir>."
        case .languageUnavailable:
            "Apple on-device dictation for \(dictationLocale.identifier) is unavailable. Install that dictation language in macOS settings, or set another one in data/agent-footer/language."
        case .microphoneDenied:
            "Allow microphone access in macOS Settings → Privacy & Security → Microphone."
        case .microphoneUnavailable:
            "Could not start recording. Check the selected microphone in macOS Sound settings."
        case .recordingInterrupted:
            "Recording was interrupted. Check the microphone connection and try again."
        case .recordingLimit:
            "Recording stopped after nine minutes."
        case .audioFormatUnavailable:
            "Could not prepare the audio format for local dictation."
        case .audioBufferOverflow:
            "Recognition fell behind the recording. Dictation stopped."
        }
    }
}

// Words the recogniser should prefer: developer terms, plus one per line from
// data/agent-footer/vocabulary.txt (optional, the person's own).
private func vocabulary() -> [String] {
    var words = ["Claude", "Claude Code", "Codex", "Herdr", "MCP", "API", "JSON", "TOML", "YAML", "Git",
                 "GitHub", "pull request", "commit", "push", "merge", "rebase", "deploy", "endpoint",
                 "frontend", "backend", "TypeScript", "JavaScript", "Python", "Swift", "React", "Node",
                 "npm", "Docker", "Kubernetes", "PostgreSQL", "Redis", "SQL", "CLI", "UI", "UX", "README", "skill", "hook", "prompt",
                 "subagent", "plugin", "tokens", "refactoring", "repository"]
    let home = ProcessInfo.processInfo.environment["HERDR_APP_HOME"] ?? (NSHomeDirectory() + "/.config/herdr-app")
    if let text = try? String(contentsOfFile: home + "/data/agent-footer/vocabulary.txt", encoding: .utf8) {
        words += text.split(whereSeparator: \.isNewline).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }
    return Array(words.prefix(500))
}

// Server engines: we only record audio; asr_server.py turns it into text (docs/asr-contract.md).
private let serverEngines: Set<String> = ["gigaam", "whisper", "parakeet", "openai", "deepgram"]

private func isServerEngine(_ choice: String) -> Bool { serverEngines.contains(choice) }

// Which recogniser: Apple's "dictation" (DictationTranscriber, classic dictation) or "speech"
// (SpeechTranscriber, the newer general model), or a server engine. Chosen in data/agent-footer/engine.
private func engineChoice() -> String {
    let home = ProcessInfo.processInfo.environment["HERDR_APP_HOME"] ?? (NSHomeDirectory() + "/.config/herdr-app")
    if let forced = ProcessInfo.processInfo.environment["AF_DICTATION_ENGINE"] { return forced }
    let text = (try? String(contentsOfFile: home + "/data/agent-footer/engine", encoding: .utf8)) ?? ""
    let choice = text.trimmingCharacters(in: .whitespacesAndNewlines)
    return choice == "speech" || isServerEngine(choice) ? choice : "dictation"
}

private func speechInstalled() async -> Bool {
    guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: dictationLocale) else { return false }
    return await SpeechTranscriber.installedLocales.contains(locale)
}

private func speechTranscriber() -> SpeechTranscriber {
    SpeechTranscriber(locale: dictationLocale, transcriptionOptions: [], reportingOptions: [.volatileResults], attributeOptions: [])
}

// Downloads Apple's SpeechTranscriber model for the dictation language through the system (AssetInventory).
private func installSpeech() async throws -> String {
    guard await SpeechTranscriber.supportedLocale(equivalentTo: dictationLocale) != nil else {
        return "unsupported"
    }
    if await speechInstalled() { return "installed" }
    if let request = try await AssetInventory.assetInstallationRequest(supporting: [speechTranscriber()]) {
        try await request.downloadAndInstall()
    }
    return await speechInstalled() ? "installed" : "missing"
}

private func checkInstalledLanguage() async throws {
    guard let supportedLocale = await DictationTranscriber.supportedLocale(equivalentTo: dictationLocale),
          await DictationTranscriber.installedLocales.contains(supportedLocale) else {
        throw DictationError.languageUnavailable
    }
}

private func transcribe(_ audioURL: URL) async throws -> String {
    let file = try AVAudioFile(forReading: audioURL)
    guard file.length > 0 else { return "" }
    let transcriber = DictationTranscriber(locale: dictationLocale, preset: .progressiveLongDictation)
    let analyzer = SpeechAnalyzer(modules: [transcriber])
    try await analyzer.prepareToAnalyze(in: file.processingFormat)
    let results = Task {
        var passages: [String] = []
        for try await result in transcriber.results where result.isFinal {
            let text = String(result.text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty {
                passages.append(text)
            }
        }
        return passages.joined(separator: " ")
    }
    defer { results.cancel() }

    do {
        if let endTime = try await analyzer.analyzeSequence(from: file) {
            try await analyzer.finalizeAndFinish(through: endTime)
        } else {
            await analyzer.cancelAndFinishNow()
        }
        return try await results.value
    } catch {
        await analyzer.cancelAndFinishNow()
        throw error
    }
}

private func requestMicrophoneAccess() async throws {
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized:
        return
    case .notDetermined:
        if await AVCaptureDevice.requestAccess(for: .audio) { return }
    default:
        break
    }
    throw DictationError.microphoneDenied
}

private struct CaptureLease {
    let parent = getppid()
    let heartbeat: String

    var isActive: Bool {
        guard parent > 1, getppid() == parent,
              let attributes = try? FileManager.default.attributesOfItem(atPath: heartbeat),
              let modified = attributes[.modificationDate] as? Date else {
            return false
        }
        return abs(Date().timeIntervalSince(modified)) < 4
    }
}

private final class ConverterInput: @unchecked Sendable {
    private var buffer: AVAudioPCMBuffer?
    private let ending: Bool

    init(_ buffer: AVAudioPCMBuffer?) {
        self.buffer = buffer
        ending = buffer == nil
    }

    // AVAudioConverter polls this input synchronously within one convert call.
    func take(_ status: UnsafeMutablePointer<AVAudioConverterInputStatus>) -> AVAudioBuffer? {
        guard let buffer else {
            status.pointee = ending ? .endOfStream : .noDataNow
            return nil
        }
        self.buffer = nil
        status.pointee = .haveData
        return buffer
    }
}

private final class PCMStream: @unchecked Sendable {
    let sequence: AsyncThrowingStream<AnalyzerInput, Error>
    private let continuation: AsyncThrowingStream<AnalyzerInput, Error>.Continuation
    private let converter: AVAudioConverter
    private let lock = NSLock()
    private var closed = false
    private var failure: Error?

    init(from input: AVAudioFormat, to output: AVAudioFormat) throws {
        guard let converter = AVAudioConverter(from: input, to: output) else {
            throw DictationError.audioFormatUnavailable
        }
        self.converter = converter
        (sequence, continuation) = AsyncThrowingStream.makeStream(bufferingPolicy: .bufferingOldest(64))
    }

    // The audio tap supplies borrowed buffers. Conversion produces an owned
    // buffer before the tap returns, including when both formats match.
    func tap() -> AVAudioNodeTapBlock {
        { buffer, _ in self.append(buffer) }
    }

    func append(_ buffer: AVAudioPCMBuffer) {
        lock.withLock {
            guard !closed, buffer.frameLength > 0 else { return }
            do {
                _ = try convert(buffer)
            } catch {
                failure = error
                closed = true
                continuation.finish(throwing: error)
            }
        }
    }

    func check() throws {
        try lock.withLock {
            if let failure { throw failure }
        }
    }

    func finish() throws {
        try lock.withLock {
            if let failure { throw failure }
            guard !closed else { return }
            defer {
                closed = true
                continuation.finish()
            }
            while try convert(nil) {}
        }
    }

    func cancel() {
        lock.withLock {
            closed = true
            continuation.finish()
        }
    }

    private func convert(_ input: AVAudioPCMBuffer?) throws -> Bool {
        let scale = converter.outputFormat.sampleRate / converter.inputFormat.sampleRate
        let capacity = AVAudioFrameCount(ceil(Double(input?.frameLength ?? 0) * scale)) + 512
        guard let output = AVAudioPCMBuffer(pcmFormat: converter.outputFormat, frameCapacity: capacity) else {
            throw DictationError.audioFormatUnavailable
        }
        let source = ConverterInput(input)
        var error: NSError?
        let status = converter.convert(to: output, error: &error) { _, status in
            source.take(status)
        }
        if let error { throw error }
        guard status != .error else { throw DictationError.audioFormatUnavailable }
        if output.frameLength > 0 {
            switch continuation.yield(AnalyzerInput(buffer: output)) {
            case .enqueued:
                break
            case .dropped:
                throw DictationError.audioBufferOverflow
            default:
                throw DictationError.recordingInterrupted
            }
        }
        return output.frameLength > 0 && status != .endOfStream
    }
}

// GigaAM: no Apple recogniser; microphone audio goes to <dir>/audio.pcm as 16 kHz mono
// PCM16, and asr_server.py reads it. <dir>/pcm-done marks the end.
private final class PCMFileSink: @unchecked Sendable {
    private let converter: AVAudioConverter
    private let output: AVAudioFormat
    private let handle: FileHandle
    private let done: URL
    private let lock = NSLock()
    private var failure: Error?
    private var closed = false

    init(from input: AVAudioFormat, in directory: URL) throws {
        guard let output = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true),
              let converter = AVAudioConverter(from: input, to: output) else {
            throw DictationError.audioFormatUnavailable
        }
        let path = directory.appending(path: "audio.pcm")
        FileManager.default.createFile(atPath: path.path, contents: nil)
        self.handle = try FileHandle(forWritingTo: path)
        self.output = output
        self.converter = converter
        self.done = directory.appending(path: "pcm-done")
    }

    func tap() -> AVAudioNodeTapBlock {
        { buffer, _ in self.append(buffer) }
    }

    func append(_ buffer: AVAudioPCMBuffer) {
        lock.withLock {
            guard !closed, failure == nil, buffer.frameLength > 0 else { return }
            let capacity = AVAudioFrameCount(Double(buffer.frameLength) * 16000 / buffer.format.sampleRate) + 64
            guard let out = AVAudioPCMBuffer(pcmFormat: output, frameCapacity: capacity) else { return }
            var given = false
            var error: NSError?
            converter.convert(to: out, error: &error) { _, status in
                if given { status.pointee = .noDataNow; return nil }
                given = true
                status.pointee = .haveData
                return buffer
            }
            if let error { failure = error; return }
            guard out.frameLength > 0, let data = out.int16ChannelData else { return }
            handle.write(Data(bytes: data[0], count: Int(out.frameLength) * 2))
        }
    }

    func check() throws {
        try lock.withLock { if let failure { throw failure } }
    }

    func finish() {
        lock.withLock {
            guard !closed else { return }
            closed = true
            try? handle.close()
            try? Data().write(to: done, options: .atomic)
        }
    }
}

private struct StreamingAnalysis {
    let audio: PCMStream
    let analyzer: SpeechAnalyzer
    let results: Task<Void, Error>

    func finish() async throws {
        try audio.finish()
        try await analyzer.finalizeAndFinishThroughEndOfInput()
        try await results.value
    }

    func cancel() async {
        results.cancel()
        audio.cancel()
        await analyzer.cancelAndFinishNow()
    }
}

private func startStreaming(
    from inputFormat: AVAudioFormat,
    publishingIn stateDirectory: URL,
    canPublish: @escaping @Sendable () -> Bool
) async throws -> StreamingAnalysis {
    let useSpeech = engineChoice() == "speech" ? await speechInstalled() : false
    let module: any SpeechModule
    let dictation: DictationTranscriber?
    let speech: SpeechTranscriber?
    if useSpeech {
        speech = speechTranscriber()
        dictation = nil
        module = speech!
    } else {
        let preset = DictationTranscriber.Preset.progressiveLongDictation
        // No .frequentFinalization: it trades accuracy for speed. Live text still comes from
        // volatile results, the final text from longer, better-informed passages.
        dictation = DictationTranscriber(
            locale: dictationLocale,
            contentHints: preset.contentHints,
            transcriptionOptions: preset.transcriptionOptions,
            reportingOptions: preset.reportingOptions.union([.volatileResults]),
            attributeOptions: preset.attributeOptions
        )
        speech = nil
        module = dictation!
    }
    try? Data((useSpeech ? "speech" : "dictation").utf8).write(to: stateDirectory.appending(path: "engine.txt"), options: .atomic)
    guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(
        compatibleWith: [module], considering: inputFormat
    ) else {
        throw DictationError.audioFormatUnavailable
    }
    let analyzer = SpeechAnalyzer(modules: [module])
    let audio = try PCMStream(from: inputFormat, to: format)
    try await analyzer.prepareToAnalyze(in: format)
    let context = AnalysisContext()
    context.contextualStrings[.general] = vocabulary()
    try? await analyzer.setContext(context)
    let results = Task {
        var chunkIndex = 0
        let partial = stateDirectory.appending(path: "partial.txt")
        // Volatile results are the live guess for speech not finalized yet (like Claude's
        // interim transcript); each new one replaces the last. Final ones become chunks.
        func publish(_ raw: AttributedString, _ isFinal: Bool) throws {
            let text = String(raw.characters).trimmingCharacters(in: .whitespacesAndNewlines)
            if isFinal {
                if !text.isEmpty {
                    let path = stateDirectory.appending(path: "chunk-\(chunkIndex).txt")
                    try Data(text.utf8).write(to: path, options: .atomic)
                    chunkIndex += 1
                }
                try Data().write(to: partial, options: .atomic)
            } else {
                try Data(text.utf8).write(to: partial, options: .atomic)
            }
        }
        if let speech {
            for try await result in speech.results {
                guard !Task.isCancelled, canPublish() else { return }
                try publish(result.text, result.isFinal)
            }
        } else if let dictation {
            for try await result in dictation.results {
                guard !Task.isCancelled, canPublish() else { return }
                try publish(result.text, result.isFinal)
            }
        }
    }
    do {
        try await analyzer.start(inputSequence: audio.sequence)
        return StreamingAnalysis(audio: audio, analyzer: analyzer, results: results)
    } catch {
        results.cancel()
        await analyzer.cancelAndFinishNow()
        throw error
    }
}

@MainActor
private func record(in stateDirectory: URL) async throws {
    let fileManager = FileManager.default
    let stop = stateDirectory.appending(path: "stop").path
    let cancel = stateDirectory.appending(path: "cancel").path
    let lease = CaptureLease(heartbeat: stateDirectory.appending(path: "heartbeat").path)
    let cancelled: @Sendable () -> Bool = {
        !lease.isActive || FileManager.default.fileExists(atPath: cancel)
    }
    if cancelled() || fileManager.fileExists(atPath: stop) {
        return
    }
    let server = isServerEngine(engineChoice())
    if !server {
        try await checkInstalledLanguage()
    }
    if cancelled() || fileManager.fileExists(atPath: stop) {
        return
    }
    try await requestMicrophoneAccess()
    if cancelled() || fileManager.fileExists(atPath: stop) {
        return
    }

    let engine = AVAudioEngine()
    let microphone = engine.inputNode
    let inputFormat = microphone.outputFormat(forBus: 0)
    guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
        throw DictationError.microphoneUnavailable
    }
    if server {
        try await recordPCM(engine: engine, microphone: microphone, format: inputFormat, in: stateDirectory,
                            stop: stop, cancelled: cancelled)
        return
    }
    let analysis = try await startStreaming(
        from: inputFormat,
        publishingIn: stateDirectory,
        canPublish: { !cancelled() }
    )
    if cancelled() || fileManager.fileExists(atPath: stop) {
        await analysis.cancel()
        return
    }

    microphone.installTap(onBus: 0, bufferSize: AVAudioFrameCount(inputFormat.sampleRate / 10),
                          format: inputFormat, block: analysis.audio.tap())
    var hasTap = true
    func stopCapture() {
        guard hasTap else { return }
        engine.stop()
        microphone.removeTap(onBus: 0)
        hasTap = false
    }
    do {
        try engine.start()
        try markReady(in: stateDirectory)
        // Long dictation: after 9 minutes stop like a normal release (the text stays).
        let deadline = ContinuousClock.now + .seconds(540)
        while !cancelled() && !fileManager.fileExists(atPath: stop) && ContinuousClock.now < deadline {
            guard engine.isRunning else { throw DictationError.recordingInterrupted }
            try analysis.audio.check()
            try await Task.sleep(for: .milliseconds(40))
        }
        stopCapture()
        if cancelled() {
            await analysis.cancel()
        } else {
            try await analysis.finish()
        }
    } catch {
        stopCapture()
        await analysis.cancel()
        throw error
    }
}

// The microphone is live: write the ready marker and play a short system sound, so the user knows to start talking.
private func markReady(in stateDirectory: URL) throws {
    try Data().write(to: stateDirectory.appending(path: "ready"), options: .atomic)
    let sound = Process()
    sound.executableURL = URL(fileURLWithPath: "/usr/bin/afplay")
    sound.arguments = ["/System/Library/Sounds/Ping.aiff"]
    try? sound.run()
}

@MainActor
private func recordPCM(engine: AVAudioEngine, microphone: AVAudioInputNode, format: AVAudioFormat, in stateDirectory: URL,
                       stop: String, cancelled: @escaping @Sendable () -> Bool) async throws {
    let sink = try PCMFileSink(from: format, in: stateDirectory)
    defer { sink.finish() }
    microphone.installTap(onBus: 0, bufferSize: AVAudioFrameCount(format.sampleRate / 10), format: format, block: sink.tap())
    defer {
        engine.stop()
        microphone.removeTap(onBus: 0)
    }
    try engine.start()
    try markReady(in: stateDirectory)
    try? Data("server".utf8).write(to: stateDirectory.appending(path: "engine.txt"), options: .atomic)
    let deadline = ContinuousClock.now + .seconds(540)
    while !cancelled() && !FileManager.default.fileExists(atPath: stop) && ContinuousClock.now < deadline {
        guard engine.isRunning else { throw DictationError.recordingInterrupted }
        try sink.check()
        try await Task.sleep(for: .milliseconds(40))
    }
}

private func streamFile(_ audioURL: URL, in stateDirectory: URL) async throws {
    let file = try AVAudioFile(forReading: audioURL)
    let format = file.processingFormat
    let analysis = try await startStreaming(from: format, publishingIn: stateDirectory, canPublish: { true })
    do {
        let capacity = AVAudioFrameCount(format.sampleRate / 10)
        while file.framePosition < file.length {
            guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: capacity) else {
                throw DictationError.audioFormatUnavailable
            }
            try file.read(into: buffer)
            if buffer.frameLength == 0 { break }
            analysis.audio.append(buffer)
            try analysis.audio.check()
            try await Task.sleep(for: .seconds(Double(buffer.frameLength) / format.sampleRate))
        }
        try await analysis.finish()
    } catch {
        await analysis.cancel()
        throw error
    }
}

do {
    let arguments = CommandLine.arguments
    if arguments.count == 2 && arguments[1] == "install-speech" {
        print("{\"speech\":\"\(try await installSpeech())\"}")
        exit(EXIT_SUCCESS)
    }
    if arguments.count == 2 && arguments[1] == "engines" {
        print("{\"choice\":\"\(engineChoice())\",\"speech_installed\":\(await speechInstalled())}")
        exit(EXIT_SUCCESS)
    }
    guard arguments.count >= 3 else { throw DictationError.usage }
    let path = URL(fileURLWithPath: arguments[2])
    let text: String
    switch arguments[1] {
    case "record" where arguments.count == 3:
        try await record(in: path)
        text = ""
    case "transcribe" where arguments.count == 3:
        try await checkInstalledLanguage()
        text = try await transcribe(path)
    case "stream-file" where arguments.count == 4:
        try await checkInstalledLanguage()
        try await streamFile(path, in: URL(fileURLWithPath: arguments[3]))
        text = ""
    default:
        throw DictationError.usage
    }
    let json = try JSONEncoder().encode(DictationResult(text: text))
    print(String(decoding: json, as: UTF8.self))
} catch {
    FileHandle.standardError.write(Data("\(error.localizedDescription)\n".utf8))
    exit(EXIT_FAILURE)
}
