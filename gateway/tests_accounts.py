"""账号自动发现：config/*.json 里只有真账号算账号。

OAS 会在同一个目录写运行时状态（`meta_demon_state_<账号>.json`），它们不是账号配置。
之前只看文件名，结果账号墙和日报里凭空多出两行「0 次任务」的假账号。
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main  # noqa: E402


def _make_config(root: Path):
    cfg = root / "config"
    cfg.mkdir(parents=True)
    (cfg / "LEVEL.json").write_text(json.dumps({"config_name": "LEVEL", "script": {"device": {}}}), encoding="utf-8")
    (cfg / "MAVEL.json").write_text(json.dumps({"config_name": "MAVEL", "script": {}}), encoding="utf-8")
    # 模板 / 运行时状态 / 坏文件 / 手工备份，都不该成为账号
    (cfg / "template.json").write_text(json.dumps({"script": {}}), encoding="utf-8")
    (cfg / "meta_demon_state_LEVEL.json").write_text(
        json.dumps({"date": "2026-12-08", "share_runs": 3, "demons_killed": 1}), encoding="utf-8")
    (cfg / "broken.json").write_text("{not json", encoding="utf-8")
    (cfg / "LEVEL.json.bak-20261201").write_text("{}", encoding="utf-8")


def test_discover_only_real_account_configs():
    root = Path(tempfile.mkdtemp())
    _make_config(root)
    old_root, old_accounts = main._OAS_ROOT, dict(main.ACCOUNTS)
    main._OAS_ROOT = str(root)
    main.ACCOUNTS.clear()
    try:
        main.discover_accounts()
        assert set(main.ACCOUNTS) == {"LEVEL", "MAVEL"}, main.ACCOUNTS
    finally:
        main._OAS_ROOT = old_root
        main.ACCOUNTS.clear()
        main.ACCOUNTS.update(old_accounts)


def test_discover_without_oas_root_is_noop():
    old_root, old_accounts = main._OAS_ROOT, dict(main.ACCOUNTS)
    main._OAS_ROOT = ""
    try:
        main.discover_accounts()
        assert main.ACCOUNTS == old_accounts
    finally:
        main._OAS_ROOT = old_root


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
