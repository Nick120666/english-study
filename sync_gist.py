#!/usr/bin/env python3
"""Pull latest English study data from private GitHub Gist and merge locally.

- Reads local token/gist config from .gist_sync_config.json (gitignored, chmod 600).
- Merges new vocab & existing annotations into articles_data.js (preserves local answers).
- Appends new single words (no spaces) into 不背单词_生词错词导出.txt.
- Writes unanswered questions into 待解答批注.json for AI follow-up.
"""

import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, ".gist_sync_config.json")
ARTICLES_PATH = os.path.join(BASE_DIR, "articles_data.js")
EXPORT_TXT_PATH = os.path.join(BASE_DIR, "不背单词_生词错词导出.txt")
PENDING_ANN_PATH = os.path.join(BASE_DIR, "待解答批注.json")
DEFAULT_GIST_ID = "585bc9096bd07f83f842799ba14141da"
SYNC_FILENAME = "english_study_sync.json"


def load_or_create_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if cfg.get("gistId") and cfg.get("token"):
                return cfg
        except Exception:
            pass

    print("首次使用本机自动拉取，请配置 Gist 信息（仅保存在本机，不会上传 GitHub）。")
    print("直接回车可跳过拉取、仅执行 Git 推送。")
    token = getpass.getpass("请输入 GitHub Token (gist 权限，输入时不显示): ").strip()
    if not token:
        return None
    gist_id = input(f"请输入 Gist ID（直接回车使用默认 {DEFAULT_GIST_ID}）: ").strip() or DEFAULT_GIST_ID

    cfg = {"gistId": gist_id, "token": token}
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except Exception:
        pass
    print("✓ 已保存到本机 .gist_sync_config.json（已被 .gitignore 忽略）。")
    return cfg


def fetch_gist_snapshot(gist_id, token):
    url = f"https://api.github.com/gists/{gist_id}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "english-study-sync",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    files = data.get("files") or {}
    file_obj = files.get(SYNC_FILENAME) or (next(iter(files.values()), None))
    if not file_obj or not file_obj.get("content"):
        return None
    return json.loads(file_obj["content"])


def merge_into_local(snapshot):
    if not isinstance(snapshot, dict):
        print("Gist 数据格式为空或不正确，跳过合并。")
        return

    with open(ARTICLES_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    m = re.search(r"(window\.ENGLISH_USER_DATA\s*=\s*)(\{.*\})(;?\s*)$", content, flags=re.S)
    if not m:
        print("未在 articles_data.js 中找到 window.ENGLISH_USER_DATA，跳过合并。")
        return

    local_data = json.loads(m.group(2))
    local_vocab = local_data.setdefault("vocab", {})
    local_anns = local_data.setdefault("annotations", [])
    local_ann_by_id = {a.get("id"): a for a in local_anns if isinstance(a, dict) and a.get("id")}

    # 1. Merge vocab (keep local if exists, add new from cloud)
    cloud_vocab = snapshot.get("vocab") or {}
    deleted_map = snapshot.get("deleted") or {}
    raw_del_vocab = deleted_map.get("vocab") if isinstance(deleted_map, dict) else None
    if isinstance(raw_del_vocab, dict):
        deleted_vocab = set(raw_del_vocab.keys())
    elif isinstance(raw_del_vocab, list):
        deleted_vocab = set(raw_del_vocab)
    else:
        deleted_vocab = set()

    new_vocab_keys = []
    if isinstance(cloud_vocab, dict):
        for k, v in cloud_vocab.items():
            if k in deleted_vocab:
                continue
            if k not in local_vocab and isinstance(v, dict):
                local_vocab[k] = v
                new_vocab_keys.append(k)

    # 2. Merge annotations (preserve local answers)
    cloud_anns = snapshot.get("annotations") or []
    pending_questions = []
    new_ann_count = 0
    if isinstance(cloud_anns, list):
        for a in cloud_anns:
            if not isinstance(a, dict):
                continue
            aid = a.get("id")
            if not aid:
                continue
            existing = local_ann_by_id.get(aid)
            if existing:
                if not existing.get("answer") and a.get("answer"):
                    existing["answer"] = a["answer"]
                if not existing.get("answer") and existing.get("type") == "question":
                    pending_questions.append(existing)
            else:
                local_anns.append(a)
                local_ann_by_id[aid] = a
                new_ann_count += 1
                if not a.get("answer") and a.get("type") == "question":
                    pending_questions.append(a)

    # Save articles_data.js only if changed
    if new_vocab_keys or new_ann_count:
        new_json = json.dumps(local_data, ensure_ascii=False, indent=2)
        new_content = content[:m.start()] + m.group(1) + new_json + m.group(3)
        with open(ARTICLES_PATH, "w", encoding="utf-8") as f:
            f.write(new_content)

    # 3. Append new single words to 不背单词_生词错词导出.txt
    existing_words = []
    existing_set = set()
    if os.path.exists(EXPORT_TXT_PATH):
        with open(EXPORT_TXT_PATH, "r", encoding="utf-8") as f:
            for line in f:
                w = line.strip()
                if w:
                    existing_words.append(w)
                    existing_set.add(w.lower())

    added_single = []
    for k in new_vocab_keys:
        w = str(k).strip()
        if not w or " " in w:
            continue
        if w.lower() not in existing_set:
            existing_set.add(w.lower())
            existing_words.append(w)
            added_single.append(w)

    if added_single:
        with open(EXPORT_TXT_PATH, "w", encoding="utf-8") as f:
            for w in sorted(set(existing_words), key=lambda x: x.lower()):
                f.write(w + "\n")

    # 4. Write unanswered questions file for AI to read next time
    if pending_questions:
        with open(PENDING_ANN_PATH, "w", encoding="utf-8") as f:
            json.dump(pending_questions, f, ensure_ascii=False, indent=2)
    elif os.path.exists(PENDING_ANN_PATH):
        os.remove(PENDING_ANN_PATH)

    print(f"✓ Gist 合并完成：新增生词 {len(new_vocab_keys)} 个（追加到不背单词 {len(added_single)} 个），新增批注 {new_ann_count} 条，待解答疑问 {len(pending_questions)} 条。")


def main():
    cfg = load_or_create_config()
    if not cfg:
        print("已跳过 Gist 拉取。")
        return
    try:
        print("正在从私有 Gist 拉取最新生词与批注…")
        snapshot = fetch_gist_snapshot(cfg["gistId"], cfg["token"])
        merge_into_local(snapshot)
    except urllib.error.HTTPError as e:
        print(f"⚠ Gist 拉取失败（HTTP {e.code}），请检查 Token 或 Gist ID。")
    except Exception as e:
        print(f"⚠ Gist 拉取失败：{e}")


if __name__ == "__main__":
    main()
