"""ZSX fib arrows — ZoneSyncXAU.pine: the display bands handed to the drawing side carry "contains an up / down fib" flags.

    python3 tests/zsx_fibarrow_sim.py

Runs the translated "ZSX Logic" f_zxOut (tests/zsx_sim.py's zsx_env) on hand-made display bands and checks:
  * 1 band = 11 numbers; the first 9 are the old layout unchanged, 10th = up fib (typ 5, sub 1), 11th = down fib (typ 5, sub -1)
  * a fib merged with other kinds still sets its flag; up + down fibs in one band set both; several fibs of one direction -> 1
  * bands without a fib, and grey (gone) bands, set neither
  * the drawing side reads 11 numbers per band and draws at most one arrow per direction per band (static check)
PINE_NOT_VERIFIED: the arrow lines themselves (vertical line with an arrow head from the band edge, colour, width, the 500
line limit) are only checked statically.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zsx_sim as zs      # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))


def main():
    env = zs.zsx_env()
    S = env["ZxS"].new()
    LbZone, ZxG = env["LbZone"], env["ZxG"]
    seq = [0]

    def zone(typ, tf, sub, bot, top):
        seq[0] += 1
        return LbZone.new(seq[0], typ, tf, sub, (bot + top) / 2, bot, top, 0.5, 0.0, seq[0], 0, 0, 0)

    def band(mem, gone=False):
        bot = min(z.bot for z in mem)
        top = max(z.top for z in mem)
        return ZxG.new(bot, top, gone, list(mem), 0, 0, 0, mem[0])

    cases = [
        ("フィボ上昇だけ", [zone(5, 1, 1, 10, 14)], False, (1, 0)),
        ("フィボ下降だけ", [zone(5, 2, -1, 20, 24)], False, (0, 1)),
        ("水平線 + 上昇フィボ (統合)", [zone(2, 2, 1, 30, 34), zone(5, 1, 1, 32, 36)], False, (1, 0)),
        ("POC + 下降フィボ (統合)", [zone(3, 1, 0, 40, 44), zone(5, 2, -1, 41, 45)], False, (0, 1)),
        ("上昇フィボ + 下降フィボ", [zone(5, 1, 1, 50, 54), zone(5, 2, -1, 52, 56)], False, (1, 1)),
        ("上昇フィボ 3 つ (同方向)", [zone(5, 1, 1, 60, 64), zone(5, 1, 1, 61, 65), zone(5, 2, 1, 62, 66)], False, (1, 0)),
        ("フィボなし (アキュム + 水平線)", [zone(0, 1, 1, 70, 74), zone(2, 3, -1, 71, 75)], False, (0, 0)),
        ("フィボ以外の sub = 1 / -1 (ZC 高値・安値、ZA 上辺)", [zone(2, 2, 1, 80, 84), zone(2, 2, -1, 81, 85), zone(0, 1, 1, 82, 86)], False, (0, 0)),
        ("灰色の帯 (消えた帯。上昇フィボだった)", [zone(5, 1, 1, 90, 94)], True, (0, 0)),
    ]
    S.ds = [band(m, g) for _, m, g, _ in cases]
    gf, tk = env["f_zxOut"](S)
    check("1 帯 = 11 個 (9 + 上昇 / 下降フィボの有無)", len(gf) == 11 * len(cases), f"{len(gf)}")
    for i, (name, mem, gone, want) in enumerate(cases):
        o = i * 11
        got = (int(gf[o + 9]), int(gf[o + 10]))
        check(f"F {name}: (上昇, 下降) = {want}", got == want, f"{got}")
        check(f"F {name}: 先頭 9 個 (下限・上限・灰色) は従来の並び",
              gf[o] == min(z.bot for z in mem) and gf[o + 1] == max(z.top for z in mem) and gf[o + 4] == (1 if gone else 0))

    # static checks of the drawing side
    src = open(os.path.join(ROOT, "ZoneSyncXAU.pine"), encoding="utf-8").read()
    draw = src[src.index("var array<box>   zxBoxes"):src.index("// 06. 診断")]
    check("S 描画側: 1 帯 11 個で読む (/ 11、* 11)。旧い 9 の読み方が残っていない",
          "array.size(zxGf) / 11" in draw and draw.count("i * 11") == 2 and "/ 9)" not in draw and "i * 9" not in draw)
    check("S 描画側: 矢印は帯ごとに上昇 1 本 (o + 9) と下降 1 本 (o + 10) まで、灰色の帯には描かない。旧い文字の矢印 (ラベル) は無い",
          draw.count("line.new(") == 2 and "o + 9) == 1" in draw and "o + 10) == 1" in draw and "o + 4) != 1" in draw
          and '"↑"' not in draw and '"↓"' not in draw)
    check("S 描画側: 描き直しのたびに前の矢印の線を全部消してから描く (古い矢印が残らない・重複しない)",
          re.search(r"for a in zxArrows\s+line\.delete\(a\)", draw) is not None and "array.clear(zxArrows)" in draw
          and "var array<line>  zxArrows" in draw)
    check("S 線は全体 500 まで (max_lines_count = 500。超えた分は描かずに数える)",
          draw.count("array.size(zxArrows) < 500") == 2 and "zxArrSkip += 1" in draw and "max_lines_count = 500" in src)
    m_up = re.search(r"line\.new\(ax, top, ax, top \+ zxFibLen,.*?color = zxFibUpC, style = line\.style_arrow_right, width = zxFibW\)", draw, re.S)
    m_dn = re.search(r"line\.new\(ax, bot, ax, bot - zxFibLen,.*?color = zxFibDnC, style = line\.style_arrow_right, width = zxFibW\)", draw, re.S)
    check("S 上昇 = 始点 (ax, top) → 終点 (ax, top + 長さ)、下降 = 始点 (ax, bot) → 終点 (ax, bot − 長さ)。始点と終点の横位置は同じ (垂直)、"
          "終点側に矢じり (style_arrow_right)、太さ・長さ・色は設定", m_up is not None and m_dn is not None and "int   ax  = time + zxStep" in draw)
    check("S 横位置は名称ラベル (time + 3 本) の左隣 (time + 1 本)。帯の箱は extend.right なので根元は帯の辺に接する",
          "label.new(time + 3 * zxStep" in draw and "extend = extend.right" in draw)
    check("S 設定: 矢印の長さ ($) と線の太さ",
          'zxFibLen = input.float(' in src and 'zxFibW   = input.int(' in src)
    check("S 初期色 上昇 = 緑 / 下降 = 赤",
          'input.color(color.green, "上昇' in src and 'input.color(color.red, "下降' in src)
    check("S 計算側 (ZSX Logic) で変えたのは f_zxOut の出力だけ (f_zeSet は typ 5 / sub = int(d) のまま)",
          "LbZone z = f_lbNew(S, 5, k, int(d), p, p - zHalf, p + zHalf, r, t, int(id))" in src)

    bad = [r for r in RESULTS if not r[1]]
    for n, ok, d in RESULTS:
        print(("PASS " if ok else "FAIL ") + n + (("  " + d) if (d and not ok) else ""))
    print(f"{len(RESULTS) - len(bad)}/{len(RESULTS)} passed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
