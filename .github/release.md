## 下载

| 系统 | 文件 |
|---|---|
| Windows | `pdfread-windows-x64.zip` |
| macOS | `pdfread-macos-arm64.dmg`（Apple Silicon） |
| Linux | `pdfread-linux-x64.tar.gz` |

> macOS 包为 Apple Silicon（M 系列）专用。Intel 芯片的 Mac 暂不支持，
> 请从源码运行：`pip install .` 后执行 `pdfread`。

## 使用

1. 下载对应系统的文件并解压 / 安装
2. 双击 `pdfread` 启动阅读器
3. 在右上角「设置」中选择服务、填写密钥
4. 在界面中选择或拖入 PDF

## 注意

- **macOS 首次打开**：当前包未使用 Apple Developer ID 签名和 Notarization（公证），
  Gatekeeper 会提示「无法验证是否包含可能危害 Mac 安全或泄漏隐私的恶意软件」。
  请右键点击 App →「打开」→ 再次确认；这是 macOS 对未签名第三方 App 的标准提示，不代表检测到了恶意软件。
  若显示「已损坏」，在终端执行：`xattr -cr /Applications/pdfread.app`
- **Windows**：若被 SmartScreen 拦截，点击「更多信息」→「仍要运行」。
  个别杀毒软件可能对 PyInstaller 产物误报。
