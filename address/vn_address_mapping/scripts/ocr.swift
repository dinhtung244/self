import Foundation
import Vision
import AppKit

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = false
let supported = try request.supportedRecognitionLanguages()
if CommandLine.arguments.count < 2 {
    print(try String(data: JSONSerialization.data(withJSONObject: supported), encoding: .utf8)!)
    exit(0)
}
let vietnamese = supported.first { $0.hasPrefix("vi-") }
request.recognitionLanguages = vietnamese.map { [$0, "en-US"] } ?? ["en-US"]
let url = URL(fileURLWithPath: CommandLine.arguments[1])
let handler = VNImageRequestHandler(url: url, options: [:])
try handler.perform([request])
let rows: [[String: Any]] = (request.results ?? []).compactMap { result in
    guard let best = result.topCandidates(1).first else { return nil }
    let b = result.boundingBox
    return ["text": best.string, "confidence": best.confidence, "x": b.origin.x,
            "y": 1 - b.origin.y - b.height, "width": b.width, "height": b.height]
}
let out: [String: Any] = ["languages": request.recognitionLanguages, "supports_vietnamese": vietnamese != nil, "lines": rows]
print(try String(data: JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
