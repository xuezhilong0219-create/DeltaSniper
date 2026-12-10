# -*- coding: utf-8 -*-
"""档案打包：模板/基准图随档案走，导出导入不丢图，旧绝对路径兼容。"""
import json
import os
import shutil

from PIL import Image

from _support import TMP, check, done

from dsniper import profiles
from dsniper.config import ASSETS_DIR_NAME, Config, Step

DIR = os.path.join(TMP, "pack_profiles")


def make_image(path: str) -> None:
    Image.new("RGB", (40, 20), (60, 220, 120)).save(path)


def main():
    shutil.rmtree(DIR, ignore_errors=True)
    os.makedirs(DIR, exist_ok=True)
    profiles.PROFILE_DIR = DIR
    profiles.profile_path = lambda name, directory=None: os.path.join(
        DIR, name + ".json")

    print("[打包] 保存时模板图进 assets/，JSON 存相对路径")
    tpl_src = os.path.join(TMP, "src_template.png")
    make_image(tpl_src)
    ref_src = os.path.join(TMP, "src_reference.png")
    make_image(ref_src)
    cfg = Config(name="打包样例", steps=[
        Step(name="找图", mode="template", template=tpl_src),
        Step(name="看变化", mode="diff", reference=ref_src),
    ])
    saved = cfg.save(os.path.join(DIR, "打包样例.json"))

    with open(saved, "r", encoding="utf-8") as f:
        raw = json.load(f)
    rel_tpl = raw["steps"][0]["template"]
    rel_ref = raw["steps"][1]["reference"]
    check("模板存为相对路径", rel_tpl.startswith(ASSETS_DIR_NAME + "/"), rel_tpl)
    check("基准图存为相对路径", rel_ref.startswith(ASSETS_DIR_NAME + "/"), rel_ref)
    assets_dir = os.path.join(DIR, ASSETS_DIR_NAME)
    check("assets 目录已建", os.path.isdir(assets_dir))
    check("模板副本存在", any("template" in n or n.endswith(".png")
                              for n in os.listdir(assets_dir)), os.listdir(assets_dir))

    print("[打包] 读回时相对路径解析成绝对路径")
    back = Config.load(saved)
    tpl_back = back.steps[0].template
    ref_back = back.steps[1].reference
    check("模板解析为绝对路径", os.path.isabs(tpl_back) and os.path.exists(tpl_back), tpl_back)
    check("基准图解析为绝对路径", os.path.isabs(ref_back) and os.path.exists(ref_back), ref_back)

    print("[打包] 导出：JSON + assets/ 一起复制")
    export_dir = os.path.join(TMP, "pack_export")
    shutil.rmtree(export_dir, ignore_errors=True)
    os.makedirs(export_dir, exist_ok=True)
    dest = os.path.join(export_dir, "分享.json")
    profiles.export_profile(saved, dest)
    check("导出 JSON 存在", os.path.exists(dest))
    check("导出目录带 assets", os.path.isdir(os.path.join(export_dir, ASSETS_DIR_NAME)))
    exp_assets = os.listdir(os.path.join(export_dir, ASSETS_DIR_NAME))
    check("导出 assets 有图", len(exp_assets) >= 2, str(exp_assets))

    print("[打包] 导入：新档案把图收进自己的 assets/")
    imported = profiles.import_profile(dest)
    check("导入生成新文件", os.path.exists(imported), imported)
    icfg = Config.load(imported)
    itpl = icfg.steps[0].template
    check("导入后模板可读", os.path.exists(itpl), itpl)

    print("[打包] 旧绝对路径档案兼容")
    legacy = os.path.join(DIR, "旧档案.json")
    legacy_cfg = Config(name="旧档案", steps=[
        Step(name="老模板", mode="template", template=tpl_src)])
    with open(legacy, "w", encoding="utf-8") as f:
        json.dump(legacy_cfg.to_dict(), f, ensure_ascii=False)
    old = Config.load(legacy)
    check("旧绝对路径保留且可读", os.path.isabs(old.steps[0].template)
          and os.path.exists(old.steps[0].template), old.steps[0].template)

    done("PACKAGING")


if __name__ == "__main__":
    main()
