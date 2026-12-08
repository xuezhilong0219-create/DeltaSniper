"""DeltaSniper —— 《三角洲行动》交易行 / 商城 高速抢购助手。

设计要点（与常见开源脚本的差异）：
1) 抓屏用 GDI BitBlt 只抓"按钮那一小块"，单次 ~0.1ms，替代 pyautogui（全屏 ~40ms）；
2) 不做 OCR：判断"是否可购买"用的是按钮区域的绿色像素占比（状态机取真值），
   比 OCR 倒计时快 1~2 个数量级，也不依赖 Tesseract；
3) 点击用 ctypes 调 SendInput（硬件级注入），比 pyautogui.click 的软件层可靠、延迟低；
4) 全流程状态机：守候 → 解锁瞬间连点购买 → 弹窗出现连点确认 → 结算。
"""

__version__ = "1.0.0"
__all__ = ["config", "capture", "vision", "inputs", "engine", "hotkeys", "winapi"]
