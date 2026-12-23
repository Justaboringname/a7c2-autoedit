// 把原片放进"照片", 修图效果作为"编辑"加在上面: 条目本身还是 RAW, 随时可以复原。
// 用法 (由 pipeline.py 通过 open 启动, 这样权限算在这个 app 自己头上): a7c2-photos 输入.json 输出.json
import CryptoKit
import Foundation
import Photos
import UniformTypeIdentifiers

struct Job: Codable { var cmd: String; var album: String; var id: String?; var name: String?; var original: String?; var rendered: String?; var date: Double? }
struct Reply: Codable { var error: String?; var id: String?; var how: String?; var original: String?; var rendered: String?; var ids: [String]?; var w: Int?; var h: Int? }
struct Fail: Error { let text: String; init(_ t: String) { text = t } }

let lib = PHPhotoLibrary.shared()

func album(_ name: String, create: Bool) throws -> PHAssetCollection? {
    let o = PHFetchOptions(); o.predicate = NSPredicate(format: "title = %@", name)
    func find() -> PHAssetCollection? { PHAssetCollection.fetchAssetCollections(with: .album, subtype: .albumRegular, options: o).firstObject }
    if let a = find() { return a }
    if !create { return nil }
    try lib.performChangesAndWait { PHAssetCollectionChangeRequest.creationRequestForAssetCollection(withTitle: name) }
    return find()
}

func asset(_ id: String) -> PHAsset? { PHAsset.fetchAssets(withLocalIdentifiers: [id], options: nil).firstObject }

func sha(_ r: PHAssetResource) throws -> String {
    var h = SHA256(); var err: Error?; let s = DispatchSemaphore(value: 0)
    let o = PHAssetResourceRequestOptions(); o.isNetworkAccessAllowed = true
    PHAssetResourceManager.default().requestData(for: r, options: o, dataReceivedHandler: { h.update(data: $0) }, completionHandler: { err = $0; s.signal() })
    s.wait(); if let err { throw err }
    return h.finalize().map { String(format: "%02x", $0) }.joined()
}

func fill(_ out: PHContentEditingOutput, _ rendered: String) throws {
    out.adjustmentData = PHAdjustmentData(formatIdentifier: "com.justaboringname.a7c2-autoedit", formatVersion: "1", data: Data("autoedit".utf8))
    let to = try out.renderedContentURL(for: .heic)
    try? FileManager.default.removeItem(at: to)
    try FileManager.default.copyItem(at: URL(fileURLWithPath: rendered), to: to)
}

func put(_ j: Job) throws -> Reply {
    guard let name = j.name, let original = j.original, let date = j.date, let al = try album(j.album, create: true) else { throw Fail("参数不全") }
    var old = j.id.flatMap(asset)
    if j.id != nil && old == nil { throw Fail("照片里已经没有这张了: \(name)") }
    if old == nil {                                      // 上次导入了但没来得及记账的, 按文件名认领。名字带哈希, 不会认错
        PHAsset.fetchAssets(in: al, options: nil).enumerateObjects { a, _, stop in
            if PHAssetResource.assetResources(for: a).contains(where: { $0.type == .photo && $0.originalFilename == name }) { old = a; stop.pointee = true }
        }
    }
    if let a = old {
        var input: PHContentEditingInput?; let s = DispatchSemaphore(value: 0)
        if j.rendered != nil {
            let o = PHContentEditingInputRequestOptions(); o.isNetworkAccessAllowed = true; o.canHandleAdjustmentData = { _ in true }
            a.requestContentEditingInput(with: o) { i, _ in input = i; s.signal() }
            s.wait(); if input == nil { throw Fail("照片不让改这张: \(name)") }
        }
        var bad: Error?
        try lib.performChangesAndWait {
            let r = PHAssetChangeRequest(for: a); r.creationDate = Date(timeIntervalSince1970: date)
            if let input, let p = j.rendered { let out = PHContentEditingOutput(contentEditingInput: input); do { try fill(out, p); r.contentEditingOutput = out } catch { bad = error } }
        }
        if let bad { throw bad }
        return Reply(id: a.localIdentifier, how: "更新")
    }
    var id: String?; var bad: Error?
    if let p = j.rendered, !FileManager.default.fileExists(atPath: p) { throw Fail("找不到 \(p)") }
    try lib.performChangesAndWait {                      // 原片、修图效果、时间、相簿一次提交: 要么全成, 要么全没有
        let r = PHAssetCreationRequest.forAsset(); let o = PHAssetResourceCreationOptions(); o.originalFilename = name
        r.addResource(with: .photo, fileURL: URL(fileURLWithPath: original), options: o)
        r.creationDate = Date(timeIntervalSince1970: date)
        let ph = r.placeholderForCreatedAsset!; id = ph.localIdentifier
        if let p = j.rendered { let out = PHContentEditingOutput(placeholderForCreatedAsset: ph); do { try fill(out, p); r.contentEditingOutput = out } catch { bad = error } }
        PHAssetCollectionChangeRequest(for: al)!.addAssets([ph] as NSArray)
    }
    if let bad { throw bad }
    return Reply(id: id, how: "导入")
}

func check(_ j: Job) throws -> Reply {
    guard let id = j.id, let a = asset(id) else { return Reply(error: "照片里没有") }
    let rs = PHAssetResource.assetResources(for: a); var out = Reply(id: id, w: a.pixelWidth, h: a.pixelHeight)
    if let r = rs.first(where: { $0.type == .photo }) { out.original = try sha(r) }
    if let r = rs.first(where: { $0.type == .fullSizePhoto }) { out.rendered = try sha(r) }
    return out
}

func list(_ j: Job) throws -> Reply {
    var ids: [String] = []
    if let al = try album(j.album, create: false) { PHAsset.fetchAssets(in: al, options: nil).enumerateObjects { a, _, _ in ids.append(a.localIdentifier) } }
    return Reply(ids: ids)
}

let args = CommandLine.arguments
guard args.count == 3 else { FileHandle.standardError.write(Data("用法: a7c2-photos 输入.json 输出.json\n".utf8)); exit(2) }
DispatchQueue.global().async {
    var replies: [Reply] = []
    do {
        let jobs = try JSONDecoder().decode([Job].self, from: Data(contentsOf: URL(fileURLWithPath: args[1])))
        let s = DispatchSemaphore(value: 0); var st = PHAuthorizationStatus.notDetermined
        PHPhotoLibrary.requestAuthorization(for: .readWrite) { st = $0; s.signal() }; s.wait()
        for j in jobs {
            if st != .authorized { replies.append(Reply(error: "没有权限")); continue }
            do { replies.append(try j.cmd == "put" ? put(j) : j.cmd == "check" ? check(j) : list(j)) }
            catch let e as Fail { replies.append(Reply(error: e.text)) }
            catch { replies.append(Reply(error: "\(error)")) }
        }
    } catch { replies = [Reply(error: "\(error)")] }
    try? JSONEncoder().encode(replies).write(to: URL(fileURLWithPath: args[2]), options: .atomic)
    exit(0)
}
dispatchMain()
