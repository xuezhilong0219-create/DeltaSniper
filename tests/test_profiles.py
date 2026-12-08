# -*- coding: utf-8 -*-
"""档案管理：保存 / 列出 / 重名 / 复制 / 导出导入 / 删除 / 预设库。

注意：profiles.profile_path 的默认参数在函数定义时就已绑定，改
profiles.PROFILE_DIR 不会影响它，所以这里直接把 profile_path 换掉。
"""
import os
import shutil

from _support import TMP, check, done

from dsniper import config as cfgmod
from dsniper import presets, profiles
from dsniper.config import Config, Step, safe_filename

DIR = os.path.join(TMP, "profiles")


def main():
    shutil.rmtree(DIR, ignore_errors=True)
    os.makedirs(DIR, exist_ok=True)
    profiles.PROFILE_DIR = DIR
    profiles.profile_path = lambda name, directory=None: os.path.join(
        DIR, safe_filename(name) + ".json")

    print("[档案] 保存与列出")
    cfg = Config(name="甲", category="办公", description="说明",
                 steps=[Step(name="s1"), Step(name="s2")])
    p = profiles.save(cfg)
    check("文件已创建", os.path.exists(p), p)
    check("文件名=档案名", os.path.basename(p) == "甲.json", os.path.basename(p))
    rows = profiles.list_profiles()
    check("列表 1 条", len(rows) == 1, str(len(rows)))
    r = rows[0]
    check("列表 name", r["name"] == "甲")
    check("列表 category", r["category"] == "办公")
    check("列表 steps", r["steps"] == 2, str(r["steps"]))
    check("列表 description", r["description"] == "说明")

    print("[档案] 同名去重")
    check("unique_name 同名加序号", profiles.unique_name("甲") == "甲 2",
          profiles.unique_name("甲"))
    check("unique_name 未占用原样返回", profiles.unique_name("乙") == "乙")
    cfg2 = Config(name="甲", steps=[Step(name="其它")])
    p2 = profiles.save(cfg2)
    check("直接 save 同名会覆盖同一文件", p2 == p, p2)

    print("[档案] 复制 / 导入导出")
    cfg.name = "甲"
    p = profiles.save(cfg)
    cp = profiles.duplicate(p)
    check("复制生成新文件", cp and cp != p, str(cp))
    check("复制改名带副本", os.path.basename(cp or "").startswith("甲 副本"),
          os.path.basename(cp or ""))
    check("复制内容一致", len(profiles.load(cp).steps) == 2)
    dest = os.path.join(DIR, "share.json")
    profiles.export_profile(p, dest)
    check("导出文件存在", os.path.exists(dest))
    imported = profiles.import_profile(dest)
    check("导入后名字不冲突", os.path.basename(imported) not in ("甲.json",),
          os.path.basename(imported))
    check("导入内容完整", len(profiles.load(imported).steps) == 2)

    print("[档案] 删除")
    check("删除存在的文件", profiles.delete(p) is True)
    check("重复删除返回 False", profiles.delete(p) is False)
    check("列表数量下降", len(profiles.list_profiles()) == 3,
          str(len(profiles.list_profiles())))

    print("[档案] 预设库")
    rows2 = profiles.preset_configs()
    check(f"预设 {len(presets.PRESETS)} 个", len(rows2) == len(presets.PRESETS), str(len(rows2)))
    check("预设字段齐全", all(len(t) == 4 and all(t) for t in rows2))
    bad = []
    for pr in presets.PRESETS:
        c = pr.build()
        if not c.steps or not c.name:
            bad.append(pr.key)
        if any(s.mode not in cfgmod.MODES for s in c.steps):
            bad.append(pr.key + ":mode")
    check("每个预设都能 build 出步骤", not bad, str(bad))
    check("预设 key 唯一", len({p.key for p in presets.PRESETS}) == len(presets.PRESETS))

    print("[预设] 我的预设（用户自定义）")
    udir = os.path.join(TMP, "presets")
    shutil.rmtree(udir, ignore_errors=True)
    base = presets.build("green_click")
    base.name = "我的签到"
    key = presets.save_user(base, "我的签到", udir)
    check("保存返回 user: key", key.startswith("user:"), key)
    check("文件落到目录里", os.path.exists(os.path.join(udir, "我的签到.json")),
          os.listdir(udir))
    users = presets.user_presets(udir)
    check("读回一个用户预设", len(users) == 1 and users[0].user, str(len(users)))
    check("读回名字与分类", users[0].name == "我的签到" and users[0].category, users[0].name)
    allp = presets.all_presets(udir)
    check("内置排在用户前面", len(allp) == len(presets.PRESETS) + 1
          and not allp[0].user and allp[-1].user, str(len(allp)))
    c2 = presets.build(key, udir)
    check("按 key 能读回配置", c2 is not None and c2.name == "我的签到" and len(c2.steps) > 0,
          c2.name if c2 else None)
    try:
        presets.save_user(base, "我的签到", udir)
        dup = False
    except ValueError:
        dup = True
    check("重名被拒绝", dup)
    try:
        presets.save_user(base, "  ", udir)
        empty = False
    except ValueError:
        empty = True
    check("空名字被拒绝", empty)
    check("内置预设删不掉", presets.delete_user("green_click", udir) is False)
    check("删用户预设", presets.delete_user(key, udir) is True)
    check("删完列表回到内置数", len(presets.all_presets(udir)) == len(presets.PRESETS))
    with open(os.path.join(udir, "坏文件.json"), "w", encoding="utf-8") as f:
        f.write("{ not json")
    check("坏文件被跳过", presets.user_presets(udir) == [])

    done("PROFILES")


if __name__ == "__main__":
    main()
