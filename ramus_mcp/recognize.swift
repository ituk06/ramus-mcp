import Foundation
import Vision
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["ru-RU", "en-US"]
request.usesLanguageCorrection = true
request.minimumTextHeight = 0.006
let handler = VNImageRequestHandler(url: URL(fileURLWithPath: CommandLine.arguments[1]))
try handler.perform([request])
var lines = [[String:Any]]()
for item in request.results ?? [] {
    guard let candidate = item.topCandidates(1).first else { continue }
    let r = item.boundingBox
    lines.append(["text":candidate.string,"confidence":candidate.confidence,
                  "box":[r.minX*800,(1-r.maxY)*444,r.width*800,r.height*444]])
}
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject:lines))
