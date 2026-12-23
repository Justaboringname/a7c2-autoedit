// 插卡时由 launchd 启动。只做一件事: 用 skill 自己的 Python 跑 pipeline.py auto。
// 单独做成 app, 是为了让 macOS 的权限弹窗显示它的名字, 而不是 "python3.12"。
import Foundation

let skill = Bundle.main.bundleURL.deletingLastPathComponent()
let p = Process()
p.executableURL = skill.appendingPathComponent(".venv/bin/python")
p.arguments = [skill.appendingPathComponent("scripts/pipeline.py").path, "auto"]
do { try p.run(); p.waitUntilExit(); exit(p.terminationStatus) }
catch { FileHandle.standardError.write("启动失败: \(error)\n".data(using: .utf8)!); exit(1) }
