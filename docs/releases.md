# 桌面版发布流程

## 签名与兼容性

仓库只保存 `src/pdfread/manifest.py` 的 Ed25519 公钥。发布任务从 GitHub Actions Secret `PDFREAD_SIGNING_KEY` 读取对应的 PKCS#8 PEM 私钥，仅在判断签名方式及执行签名的步骤中使用。请离线备份私钥，避免将它放入源码、构建目录、日志或 Release。需要轮换时，先用旧密钥签发同时信任新公钥的过渡版本。

清单 `update.json` 包含 `payload` 和签名的 Base64 字符串 `signature`。签名覆盖规范化后的 UTF-8 JSON，内容包括版本、各平台文件名、字节数、SHA256 和最近十个版本的说明。1.6.0 及后续客户端不接受缺失或无效的签名。保留 `SHA256SUMS.txt` 供 1.5.x 客户端使用。清单签名与操作系统安装包签名各自独立。

## 发布前检查

1. 保持 `pyproject.toml`、`uv.lock`、`src/pdfread/__init__.py`、`pdfread.spec` 的版本一致。在 `CHANGELOG.md` 顶部添加形如 `## 1.6.1` 的版本段。
2. 运行 README 中的后端、前端和浏览器测试。检查签名公钥与保管的私钥匹配。新密钥首次启用前需在仓库中配置上述 Secret，或使用下面的离线签名流程。
3. 在获准发布的提交上推送 `vX.Y.Z` 标签。普通分支构建和不带 finalize 的手动构建不发布。

## 构建与补包

`build.yml` 创建草稿，`package.yml` 在三个平台分别测试、打包并用 `tests/frozen.py` 执行启动自检。分支推送检测到同一提交已有进行中或成功的标签构建时，会跳过重复打包。每个平台完成后，单独的上传任务将包附到同一草稿。缺少任一文件、标签版本不符、签名密钥缺失或公钥不匹配，都会阻止正式发布。

若运行器排队失败，优先重试失败的任务。也可从同一标签和相同依赖锁构建缺少的平台包，确认测试结果与来源后上传到草稿。只在对应标签上手动执行 `build.yml` 并启用 `finalize`，即可对已补齐的文件执行签名和发布。先核对三个文件均来自预期的提交。发布前工作流会核对全部五个远端文件的 SHA256。

## 离线签名

从 1.6.1 起，客户端用 PyNaCl 验签，签名工具使用的 cryptography 只在签名或测试时安装。

如果不希望将私钥交给 GitHub，保持签名 Secret 为空。草稿构建完成后，把已核实来源的三个最终安装包放到同一目录，在对应标签的干净工作区运行以下命令。

```sh
uv run --locked --extra sign scripts/sign_release.py artifacts v1.6.1 --key "$HOME/.config/pdfread-release/ed25519.pem"
```

将生成的 `update.json` 和 `SHA256SUMS.txt` 附到同一草稿。逐个比对远端摘要，确认三包及两份清单全部一致后再发布。不要修改已经正式发布的同版本二进制文件。
