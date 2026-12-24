import Cocoa
import Vision

// Fast Phone Number Patcher for Blog Images
let targetPhone = "010-5615-2118"
let phoneRegex = try! NSRegularExpression(pattern: #"(?<!\d)(?:010[-.\s]?\d{3,4}[-.\s]?\d{4}|010[-.\s]?\d{7,8}|050\d[-.\s]?\d{3,4}[-.\s]?\d{4})(?!\d)"#)

func isAlreadyTargetPhone(_ str: String) -> Bool {
    return str.contains(targetPhone)
        || str.contains("010 5615 2118")
        || str.contains("010.5615.2118")
        || str.contains("01056152118")
}

func needsPhonePatch(_ str: String) -> Bool {
    if isAlreadyTargetPhone(str) {
        return false
    }
    let range = NSRange(str.startIndex..<str.endIndex, in: str)
    if phoneRegex.firstMatch(in: str, options: [], range: range) != nil {
        return true
    }
    return str.contains("010")
        || str.contains("2340")
        || str.contains("4211")
        || str.contains("4437")
        || str.contains("9469")
        || str.contains("6353")
        || (str.contains("2118") && !str.contains("5615"))
}

func patchImageSmart(fileURL: URL) -> (Bool, String) {
    guard let nsImage = NSImage(contentsOf: fileURL) else { return (false, "Cannot open image") }
    guard let cgImage = nsImage.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return (false, "Cannot get cgImage") }

    let width = cgImage.width
    let height = cgImage.height

    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["ko-KR", "en-US"]

    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    do {
        try handler.perform([request])
    } catch {
        return (false, "OCR failed: \(error)")
    }

    guard let results = request.results, !results.isEmpty else { return (false, "No text") }

    var matches = [(String, CGRect)]()
    for obs in results {
        if let cand = obs.topCandidates(1).first {
            let str = cand.string
            if needsPhonePatch(str) {
                matches.append((str, obs.boundingBox))
            }
        }
    }

    if matches.isEmpty { return (false, "No phone match") }

    let colorSpace = CGColorSpaceCreateDeviceRGB()
    guard let context = CGContext(data: nil,
                                  width: width,
                                  height: height,
                                  bitsPerComponent: 8,
                                  bytesPerRow: width * 4,
                                  space: colorSpace,
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
        return (false, "Cannot create CGContext")
    }

    context.draw(cgImage, in: CGRect(x: 0, y: 0, width: width, height: height))
    guard let pixelData = context.data else { return (false, "No pixel data") }

    var patchedTexts = [String]()
    for (text, normRect) in matches {
        let rect = CGRect(x: normRect.origin.x * CGFloat(width),
                          y: normRect.origin.y * CGFloat(height),
                          width: normRect.size.width * CGFloat(width),
                          height: normRect.size.height * CGFloat(height))

        let sampleX = Int(min(max(0, rect.origin.x - 4), CGFloat(width - 1)))
        let sampleY = Int(min(max(0, CGFloat(height) - 1 - rect.origin.y), CGFloat(height - 1)))
        let offset = (sampleY * width + sampleX) * 4
        let r = CGFloat(pixelData.load(fromByteOffset: offset, as: UInt8.self)) / 255.0
        let g = CGFloat(pixelData.load(fromByteOffset: offset + 1, as: UInt8.self)) / 255.0
        let b = CGFloat(pixelData.load(fromByteOffset: offset + 2, as: UInt8.self)) / 255.0

        let luminance = 0.299 * r + 0.587 * g + 0.114 * b
        let isDark = luminance < 0.5

        let paddedRect = rect.insetBy(dx: -6, dy: -4)

        let bgColor = isDark ? CGColor(red: r, green: g, blue: b, alpha: 1.0) : CGColor(red: 1.0, green: 1.0, blue: 1.0, alpha: 1.0)
        context.setFillColor(bgColor)
        context.fill(paddedRect)

        let newText: String
        if text.contains("하수구수사대") {
            newText = "하수구수사대 \(targetPhone)"
        } else if text.contains("문의") || text.contains("상담") {
            newText = "상담/문의 \(targetPhone)"
        } else {
            newText = targetPhone
        }

        let textColor = isDark ? NSColor.white : NSColor.black
        var fontSize = max(10.0, paddedRect.height * 0.72)
        var font = NSFont(name: "AppleSDGothicNeo-Bold", size: fontSize) ?? NSFont.boldSystemFont(ofSize: fontSize)
        var attrs: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: textColor]
        var line = CTLineCreateWithAttributedString(NSAttributedString(string: newText, attributes: attrs))
        var textWidth = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))

        if textWidth > paddedRect.width && textWidth > 0 {
            fontSize = max(8.0, fontSize * (paddedRect.width / textWidth) * 0.95)
            font = NSFont(name: "AppleSDGothicNeo-Bold", size: fontSize) ?? NSFont.boldSystemFont(ofSize: fontSize)
            attrs = [.font: font, .foregroundColor: textColor]
            line = CTLineCreateWithAttributedString(NSAttributedString(string: newText, attributes: attrs))
            textWidth = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))
        }

        let textX = paddedRect.origin.x + (paddedRect.width - textWidth) / 2.0
        let textY = paddedRect.origin.y + (paddedRect.height - fontSize) / 2.0 + 2

        context.textPosition = CGPoint(x: textX, y: textY)
        CTLineDraw(line, context)
        patchedTexts.append("\(text) -> \(newText)")
    }

    guard let outCG = context.makeImage() else { return (false, "Cannot export CGImage") }
    let rep = NSBitmapImageRep(cgImage: outCG)
    let isPng = fileURL.pathExtension.lowercased() == "png"
    let outData: Data? = isPng
        ? rep.representation(using: .png, properties: [:])
        : rep.representation(using: .jpeg, properties: [.compressionFactor: 0.92])

    guard let data = outData else { return (false, "Cannot encode image") }

    do {
        try data.write(to: fileURL)
        return (true, patchedTexts.joined(separator: ", "))
    } catch {
        return (false, "Write failed: \(error)")
    }
}

func isImageFile(_ name: String) -> Bool {
    let lower = name.lowercased()
    return lower.hasSuffix(".jpg") || lower.hasSuffix(".jpeg") || lower.hasSuffix(".png")
}

// CLI Driver
let args = CommandLine.arguments
let fm = FileManager.default

var targetFiles = [URL]()
if args.count > 1 {
    let mode = args[1]
    if mode == "--covers" {
        let blogImages = URL(fileURLWithPath: "blog/images")
        if let dirs = try? fm.contentsOfDirectory(atPath: blogImages.path) {
            for d in dirs {
                for name in ["cover.jpg", "cover.png", "cover.JPG", "cover.PNG"] {
                    let u = blogImages.appendingPathComponent(d).appendingPathComponent(name)
                    if fm.fileExists(atPath: u.path) {
                        targetFiles.append(u)
                    }
                }
            }
        }
    } else if mode == "--all" {
        let blogImages = URL(fileURLWithPath: "blog/images")
        if let dirs = try? fm.contentsOfDirectory(atPath: blogImages.path) {
            for d in dirs {
                let dirURL = blogImages.appendingPathComponent(d)
                if let files = try? fm.contentsOfDirectory(atPath: dirURL.path) {
                    for f in files where isImageFile(f) {
                        targetFiles.append(dirURL.appendingPathComponent(f))
                    }
                }
            }
        }
    } else if mode == "--tracked" {
        let task = Process()
        task.launchPath = "/usr/bin/git"
        task.arguments = ["ls-files", "blog/images"]
        let pipe = Pipe()
        task.standardOutput = pipe
        task.launch()
        let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        task.waitUntilExit()
        for rel in out.split(separator: "\n").map(String.init) where isImageFile(rel) {
            let u = URL(fileURLWithPath: rel)
            if fm.fileExists(atPath: u.path) {
                targetFiles.append(u)
            }
        }
    } else {
        for arg in args.dropFirst() {
            var isDir: ObjCBool = false
            if fm.fileExists(atPath: arg, isDirectory: &isDir) {
                if isDir.boolValue {
                    let dirURL = URL(fileURLWithPath: arg)
                    if let files = try? fm.contentsOfDirectory(atPath: dirURL.path) {
                        for f in files.sorted() where isImageFile(f) {
                            targetFiles.append(dirURL.appendingPathComponent(f))
                        }
                    }
                } else {
                    targetFiles.append(URL(fileURLWithPath: arg))
                }
            }
        }
    }
} else {
    print("Usage: patch_images [--covers | --all | --tracked | <file_or_dir>...]")
    exit(1)
}

print("Loaded \(targetFiles.count) files to process...")

let total = targetFiles.count
var patchedCount = 0
let lock = NSLock()
let startTime = Date()

DispatchQueue.concurrentPerform(iterations: total) { idx in
    let u = targetFiles[idx]
    let (success, detail) = patchImageSmart(fileURL: u)
    if success {
        lock.lock()
        patchedCount += 1
        print("[\(patchedCount)] Patched \(u.path): \(detail)")
        lock.unlock()
    }

    if idx % 500 == 0 && idx > 0 {
        lock.lock()
        let elapsed = Date().timeIntervalSince(startTime)
        print("Progress: \(idx)/\(total) processed (\(String(format: "%.1f", elapsed))s, \(patchedCount) patched)")
        lock.unlock()
    }
}

let totalElapsed = Date().timeIntervalSince(startTime)
print("==================================================")
print("Done! Total files: \(total), Patched: \(patchedCount) in \(String(format: "%.1f", totalElapsed))s")
print("==================================================")
