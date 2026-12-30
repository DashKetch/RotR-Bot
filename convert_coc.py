"""Turns a chain of command list into a roles file for setup_group.py.

python convert_coc.py chains/arc.txt   ->   chains/arc.json
"""
import json
import re
import sys
from pathlib import Path

SMALL = {"of", "the", "and", "on"}


def role_name(text):
    """Capitalised words right after an @, so trailing sentences are ignored."""
    words, out = text.split(), []
    for n, word in enumerate(words):
        clean = word.rstrip(".,;:!?")
        starts = clean[:1].isupper() or clean[:1].isdigit() or clean == "|"
        joins = clean in SMALL and out and words[n + 1:] and words[n + 1][:1].isupper()
        if not (starts or joins):
            break
        out.append(clean)
        if clean != word:  # punctuation ends the name
            break
    return " ".join(out)


def parse(text):
    """[(is_header, name)] from highest to lowest."""
    items, header = [], None
    for line in text.splitlines():
        line = re.sub(r"^[\s>*#\-•]+", "", line).replace("**", "").replace("__", "").strip()
        if "@" not in line:
            title = line.rstrip(":").strip()
            # short lines ending in ':' are section headers
            if line.endswith(":") and len(title.split()) <= 5 and title.lower() != "chain of command":
                header = title
            continue
        before, *mentions = line.split("@")
        label = re.fullmatch(r"\s*(.{1,30}?)\s*[-–—]\s*", before)  # "CO - @Name"
        for n, mention in enumerate(mentions):
            name = role_name(mention)
            if not name:
                continue
            if label and n == 0:
                name = f"{label[1]} | {name}"
            if header:  # only headers that have roles under them are kept
                special = re.search("special|squadron", header, re.I) and "special" not in header.lower()
                items.append((True, f"--- {header}{' (Special)' if special else ''} ---"))
                header = None
            items.append((False, name))
    return items


SEPARATOR = re.compile(r"([-=_~+*•·─━═—–▬▭▰✦✧★☆|/\\])(\s?\1){2,}")


def separator_title(text):
    """The name inside a line or role like '--- HICOM ---' or '═══ Officers ═══', else None."""
    if not SEPARATOR.search(text):
        return None
    title = " ".join(re.sub(r"[^\w\s&'()|/]|_", " ", text).split()).strip(" |/")
    return title if title and len(title.split()) <= 5 else None


def parse_message(content, server_roles):
    """server_roles: [(id, name)] highest first. Returns the same items as parse()."""
    names = {str(i): name for i, name in server_roles}
    if not re.search(r"<@&\d+>", content):
        return parse(content)
    found, header, marked = [], None, False
    for line in content.splitlines():
        mentions = re.findall(r"<@&(\d+)>", line)
        if not mentions:
            clean = line.strip(" >*#•")
            short = clean.endswith(":") and len(clean.split()) <= 5 and clean.lower() != "chain of command:"
            title = separator_title(line) or (clean.rstrip(":") if short else None)
            header = title or header
        for ident in mentions:
            name = names.get(ident)
            if not name:
                continue
            if title := separator_title(name):
                header = title
            else:
                found.append((ident, name, header))
                marked = marked or bool(header)
                header = None
    if not marked:  # nothing in the message, so use the separator roles above each one in the server
        above, current = {}, None
        for ident, name in server_roles:
            current = separator_title(name) or current
            above[str(ident)] = current
        last, updated = None, []
        for ident, name, _ in found:
            title = above.get(ident)
            updated.append((ident, name, title if title != last else None))
            last = title
        found = updated

    items, seen = [], set()
    for _, name, title in found:
        if title and title.casefold() not in seen:
            seen.add(title.casefold())
            items.append((True, f"--- {title} ---"))
        if name.casefold() not in seen:
            seen.add(name.casefold())
            items.append((False, name))
    return items


def build(items):
    roles = [name for is_header, name in items if not is_header]
    if len(roles) < 2:
        raise ValueError("Found fewer than two @roles.")
    if len({r.casefold() for _, r in items}) != len(items):
        raise ValueError("Two roles or headers have the same name. Roblox needs unique names.")
    top, base = roles[0], roles[-1]  # these rename the group's Admin and Member roles
    middle = [(h, n) for h, n in items if n not in (top, base)]
    above = 1 if items[0][0] else 0  # header over the top role
    if above:
        middle = middle[1:]
    if len(middle) > 250:
        raise ValueError("Too many roles for one group.")
    step = max(1, 251 // (len(middle) + 1))
    ranks = [[name, 1 + step * (len(middle) - n)] for n, (_, name) in enumerate(middle)]
    if above:
        ranks.insert(0, [items[0][1], 254])
    return {"top": top, "top_rank": 253, "base": base, "roles": ranks}


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python convert_coc.py list.txt")
    source = Path(sys.argv[1])
    try:
        data = build(parse(source.read_text(encoding="utf-8-sig")))
    except ValueError as e:
        raise SystemExit(str(e))
    target = source.with_suffix(".json")
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"253  {data['top']}  (renames Admin)")
    for name, rank in sorted(data["roles"], key=lambda r: -r[1]):
        print(f"{rank:>3}  {name}")
    print(f"  1  {data['base']}  (renames Member)\n\nSaved {target}. Check it before running setup_group.py.")


if __name__ == "__main__":
    main()
