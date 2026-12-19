"""Local, credential-free Playwright fixture. Never call a provider."""

import asyncio
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path

import pymupdf
import uvicorn

from pdfread import server
from pdfread.translate import TransConfig, Translator


def paper(root, name, count):
    path = root / name
    with pymupdf.open() as pdf:
        pdf.set_metadata(
            {"title": "Sampling under a fixed budget" if count > 5 else "Comparison study"}
        )
        for n in range(1, count + 1):
            pg = pdf.new_page()
            pg.insert_text((55, 88), f"Experiment {n}", fontsize=18)
            if n == 20:
                pg.insert_text(
                    (55, 135),
                    "We compare uniform and adaptive sampling at the same cost. Each method",
                )
                pg.insert_text(
                    (55, 151), "uses 1,000 observations per run, with a separate validation set."
                )
                pg.insert_text((55, 210), "Results", fontsize=16)
                pg.insert_text(
                    (55, 252),
                    "The adaptive method reduces the mean error from 0.18 to 0.12. Its gain",
                )
                pg.insert_text((55, 268), "is largest for samples near the decision boundary.")
                pg.insert_text((55, 322), "Limitations", fontsize=16)
                pg.insert_text(
                    (55, 364),
                    "Results are based on simulated data. We have not evaluated distribution",
                )
                pg.insert_text((55, 380), "shift or the effect of a smaller budget.")
                continue
            for i in range(10):
                pg.insert_text(
                    (55, 132 + i * 44),
                    f"Trial {n}_{i} compared both sampling methods with a fixed budget.",
                )
        if count > 5:
            pdf.set_toc([[1, "Introduction", 1], [1, "Experiments", 5], [1, "Conclusion", count]])
            pdf[0].insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "from": pymupdf.Rect(55, 70, 168, 99),
                    "page": 4,
                    "to": pymupdf.Point(0, 75),
                }
            )
        pdf.save(path)
    return path


async def completion(self, client, messages):
    content = messages[-1]["content"]
    if isinstance(content, list):
        assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
        return "区域解读成功"
    if "术语与中文译法" in messages[0]["content"]:
        return '[{"source":"budget","target":"预算"}]'
    await asyncio.sleep(0.28)
    if "通俗解释选段" in messages[0]["content"] and "0.12" in content:
        return "示例解释 · 在相同采样预算下，平均误差由 0.18 降至 0.12，相对下降约三分之一。"
    if "Experiment 20" in content and "<<<" in content:
        texts = [
            "实验 20",
            "在相同的成本下，我们比较了均匀采样与自适应采样。固定预算为每次运行 1,000 个观测值，并使用独立的验证集。",
            "实验结果",
            "自适应方法将平均误差从 0.18 降至 0.12，越接近决策边界的样本，改进越明显。",
            "局限性",
            "本实验使用模拟数据，尚未评估分布偏移或预算缩减的影响。",
        ]
        return "\n".join(f"<<<{i}>>>\n{text}" for i, text in enumerate(texts))
    page = re.search(r"Experiment (\d+)", content)
    heading = "实验 " + page.group(1) if page else "实验"
    return (
        "\n".join(
            f"<<<{i}>>>\n"
            + (heading if i == "0" and page else "我们在固定预算下比较了两种采样方法。")
            for i in re.findall("<<<([0-9]+)>>>", content)
        )
        or "示例解释"
    )


async def stream(self, question, context, history):
    ids = re.findall(r"\[D\d+P\d+B\d+\]", context)
    yield "已找到证据 " + ids[0] + " " + ids[-1] + " [D99P77B3]"


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    os.environ.update(PDFREAD_CACHE_DIR=str(root / "cache"), PDFREAD_CONFIG_DIR=str(root / "cfg"))
    Translator._chat = completion
    Translator.ask_stream = stream
    paper(root, "Compare.pdf", 3)
    server.configure(
        paper(root, "Paper.pdf", 24),
        [root],
        TransConfig(provider="ollama", concurrency=2),
        root / "data.db",
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        (root / "port").write_text(str(sock.getsockname()[1]))
        instance = uvicorn.Server(uvicorn.Config(server.app, log_level="warning"))

        def stop_on_request():
            while not (root / "stop").exists():
                time.sleep(0.1)
            instance.should_exit = True

        threading.Thread(target=stop_on_request, daemon=True).start()
        instance.run(sockets=[sock])
