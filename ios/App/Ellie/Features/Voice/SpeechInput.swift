import AVFoundation
import Observation
import Speech

/// Push-to-talk dictation that stays on the phone. If on-device recognition is not
/// available for the phone's language, it says so instead of sending audio to Apple.
@Observable
final class SpeechInput {
    private(set) var isRecording = false
    private(set) var transcript = ""
    private(set) var error: String?

    @ObservationIgnored private let engine = AVAudioEngine()
    @ObservationIgnored private var request: SFSpeechAudioBufferRecognitionRequest?
    @ObservationIgnored private var task: SFSpeechRecognitionTask?

    func start() async {
        error = nil
        guard await Self.speechAllowed() else {
            error = "Allow Speech Recognition for Ellie in Settings to dictate."
            return
        }
        guard await AVAudioApplication.requestRecordPermission() else {
            error = "Allow the microphone for Ellie in Settings to dictate."
            return
        }
        guard let recognizer = SFSpeechRecognizer(locale: Locale.current) ?? SFSpeechRecognizer(),
            recognizer.isAvailable
        else {
            error = "Speech recognition is not available right now."
            return
        }
        guard recognizer.supportsOnDeviceRecognition else {
            let language = Locale.current.localizedString(forIdentifier: recognizer.locale.identifier) ?? "this language"
            error = "On-device dictation is not available for \(language). Type instead."
            return
        }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement, options: .duckOthers)
            try session.setActive(true, options: .notifyOthersOnDeactivation)

            let request = SFSpeechAudioBufferRecognitionRequest()
            request.requiresOnDeviceRecognition = true
            request.shouldReportPartialResults = true
            request.addsPunctuation = true
            self.request = request

            let input = engine.inputNode
            input.installTap(onBus: 0, bufferSize: 1024, format: input.outputFormat(forBus: 0), block: Self.tap(request))
            engine.prepare()
            try engine.start()
            transcript = ""
            isRecording = true
            task = recognizer.recognitionTask(with: request, resultHandler: Self.handler(for: self))
        } catch {
            self.error = "Could not start the microphone."
            stop()
        }
    }

    func stop() {
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio()
        task?.finish()
        request = nil
        task = nil
        isRecording = false
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    fileprivate func update(_ text: String, final: Bool) {
        transcript = text
        if final { stop() }
    }

    // The audio tap and the recognizer call back on their own threads, so these closures
    // must not belong to the main actor. They only pass plain values back to it.

    private nonisolated static func tap(_ request: SFSpeechAudioBufferRecognitionRequest) -> AVAudioNodeTapBlock {
        nonisolated(unsafe) let request = request
        return { buffer, _ in request.append(buffer) }
    }

    private nonisolated static func handler(for input: SpeechInput)
        -> @Sendable (SFSpeechRecognitionResult?, Error?) -> Void
    {
        { [weak input] result, error in
            let text = result?.bestTranscription.formattedString
            let final = (result?.isFinal ?? false) || error != nil
            Task { @MainActor in
                if let text { input?.update(text, final: final) } else if final { input?.stop() }
            }
        }
    }

    private nonisolated static func speechAllowed() async -> Bool {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status == .authorized)
            }
        }
    }
}

/// Reads replies aloud with the iPhone's voice.
@Observable
final class Speaker {
    @ObservationIgnored private let synthesizer = AVSpeechSynthesizer()

    func say(_ text: String) {
        stop()
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
        let utterance = AVSpeechUtterance(string: Self.speakable(text))
        utterance.voice = AVSpeechSynthesisVoice(language: Locale.current.language.minimalIdentifier)
        synthesizer.speak(utterance)
    }

    func stop() {
        if synthesizer.isSpeaking { synthesizer.stopSpeaking(at: .immediate) }
    }

    /// Code blocks and Markdown marks are not worth hearing.
    static func speakable(_ text: String) -> String {
        ReplyText.blocks(text).map {
            switch $0 {
            case .prose(let prose): prose.replacingOccurrences(of: "**", with: "").replacingOccurrences(of: "`", with: "")
            case .code: "(code shown on screen)"
            }
        }
        .joined(separator: "\n")
    }
}
