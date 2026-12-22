import Foundation
import Vision

struct Line: Encodable {
    let text: String
    let left, top, width, height: Double
    let confidence: Float
}

let data = FileHandle.standardInput.readDataToEndOfFile()
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["en-US"]
request.usesLanguageCorrection = false
request.minimumTextHeight = 0.001
let handler = VNImageRequestHandler(data: data, options: [:])
try handler.perform([request])
let entries = (request.results ?? []).compactMap { result -> Line? in
    guard let first = result.topCandidates(1).first else { return nil }
    let box = result.boundingBox
    return Line(text: first.string, left: box.minX, top: 1.0 - box.maxY,
                width: box.width, height: box.height, confidence: first.confidence)
}
let encoder = JSONEncoder()
encoder.outputFormatting = [.sortedKeys]
FileHandle.standardOutput.write(try encoder.encode(entries))
