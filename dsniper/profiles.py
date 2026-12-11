"""配置档案管理：一个 JSON 文件 = 一个场景。

目录：%USERPROFILE%\.delta_sniper\profiles\
  *.json   —— 每个文件一份配置，文件名就是档案名
  _export/ —— 导出的分享包（就是普通 JSON，方便发给别人）

首次启动会把 v1 的 config.json 迁移成「我的配置.json」，
并把内置预设落成真实文件，用户一打开就有东西可改。
"""
from __future__ import annotations

import json
import os
import shutil
import time

from .config import (ASSETS_DIR_NAME, CONFIG_PATH, PROFILE_DIR, Config,
                     ensure_dirs, safe_filename)
from . import presets


def list_profiles() -> list[dict]:
    """返回 [{path, name, category, steps, mtime, description}]，按修改时间倒序。"""
    ensure_dirs()
    out = []
    try:
        names = os.listdir(PROFILE_DIR)
    except OSError:
        return out
    for n in names:
        if not n.lower().endswith(".json"):
            continue
        path = os.path.join(PROFILE_DIR, n)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            out.append({
                "path": path,
                "name": data.get("name") or os.path.splitext(n)[0],
                "category": data.get("category") or "通用",
                "steps": len(data.get("steps") or []),
                "description": data.get("description") or "",
                "mtime": os.path.getmtime(path),
            })
        except Exception:
            out.append({
                "path": path,
                "name": os.path.splitext(n)[0] + "（损坏）",
                "category": "损坏",
                "steps": 0,
                "description": "这个文件读不动，可能被手动改坏了",
                "mtime": os.path.getmtime(path),
                "broken": True,
            })
    out.sort(key=lambda d: -d["mtime"])
    return out


def profile_path(name: str, directory: str = PROFILE_DIR) -> str:
    return os.path.join(directory, safe_filename(name) + ".json")


def save(cfg: Config, path: str | None = None) -> str:
    ensure_dirs()
    return cfg.save(path or profile_path(cfg.name))


def load(path: str) -> Config:
    return Config.load(path)


def delete(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def duplicate(path: str) -> str | None:
    cfg = load(path)
    cfg.name = unique_name(cfg.name + " 副本")
    return save(cfg)


def unique_name(base: str) -> str:
    existing = {p["name"] for p in list_profiles()}
    if base not in existing:
        return base
    for i in range(2, 200):
        cand = f"{base} {i}"
        if cand not in existing:
            return cand
    return f"{base} {int(time.time())}"


def export_profile(path: str, dest: str) -> str:
    """导出档案：JSON 连同 assets/ 里的模板/基准图一起复制到目标目录。"""
    shutil.copyfile(path, dest)
    src_dir = os.path.dirname(os.path.abspath(path))
    src_assets = os.path.join(src_dir, ASSETS_DIR_NAME)
    if os.path.isdir(src_assets):
        dst_dir = os.path.dirname(os.path.abspath(dest))
        shutil.copytree(src_assets, os.path.join(dst_dir, ASSETS_DIR_NAME),
                        dirs_exist_ok=True)
    return dest


def import_profile(src: str) -> str:
    # load 会把 src 目录下 assets/ 的相对路径解析成绝对路径；
    # save 时 pack_assets 再把这些图复制进新档案自己的 assets/，闭环不丢图。
    cfg = load(src)
    cfg.name = unique_name(cfg.name)
    return save(cfg)


def seed_defaults() -> list[str]:
    """首次运行：迁移 v1 配置 + 落盘预设。返回新建的文件。"""
    ensure_dirs()
    created = []
    if not list_profiles():
        if os.path.exists(CONFIG_PATH):
            try:
                cfg = Config.load(CONFIG_PATH)
                cfg.name = cfg.name if cfg.name and cfg.name != "未命名场景" \
                    else "我的配置"
                created.append(save(cfg))
            except Exception:
                pass
        if not created:
            for p in presets.PRESETS[:3]:
                cfg = p.build()
                cfg.name = unique_name(cfg.name)
                created.append(save(cfg))
    return created


def preset_configs() -> list[tuple[str, str, str, str]]:
    """给界面用：[(key, name, category, summary)]。"""
    return [(p.key, p.name, p.category, p.summary) for p in presets.PRESETS]
