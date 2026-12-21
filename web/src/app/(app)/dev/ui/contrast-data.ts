// Measure the semantic tokens as rendered. Use unrounded ratios for pass/fail.
type Row = { fg: string; bg: string; ratio: number; need: number };

function channels(value: string) {
  if (value.startsWith("#")) {
    let hex = value.slice(1);
    if (hex.length <= 4) hex = hex.replace(/./g, "$&$&");
    return [0, 2, 4, 6].map((i) => parseInt(hex.slice(i, i + 2) || "ff", 16) / 255);
  }
  const [r, g, b, a = 1] = (value.match(/[\d.]+/g) ?? []).map(Number);
  return [r / 255, g / 255, b / 255, a];
}

export function contrastRows(token: (name: string) => string) {
  const rows: Row[] = [];
  const luminances = new Map<string, number>();
  function luminance(name: string): number {
    const known = luminances.get(name);
    if (known !== undefined) return known;
    const [fg, bg] = name.split("@");
    const [r, g, b, a] = channels(token(fg).trim());
    const ground = bg ? channels(token(bg).trim()) : [0, 0, 0];
    const linear = [r, g, b].map((v, i) => {
      const c = v * a + ground[i] * (1 - a);
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    const result = linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722;
    luminances.set(name, result);
    return result;
  }
  function check(fg: string, bg: string, need = 4.5) {
    const a = luminance(fg), b = luminance(bg);
    rows.push({ fg, bg, ratio: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05), need });
  }
  const grounds = ["background", "surface", "overlay", "surface-muted", "raised", "sunken"];
  const tones = ["accent", "danger", "attention", "success", "info"];
  for (const fg of ["foreground", "muted-foreground", "subtle-foreground", ...tones]) {
    for (const bg of [...grounds, "hover@surface", "hover@overlay", "selected@surface", "selected@background"]) check(fg, bg);
  }
  for (const tone of tones) {
    for (const fg of [tone, "foreground", "muted-foreground"]) check(fg, tone + "-soft@surface");
  }
  for (const button of ["primary", "danger"]) {
    for (const state of ["", "-hover", "-pressed"]) check(button + "-foreground", button + state);
  }
  check("tooltip-foreground", "tooltip");
  for (const bg of grounds) {
    for (const fg of ["control", "primary", "ring"]) check(fg, bg, 3);
    for (const fg of ["rule", "rule-strong"]) check(fg, bg, 1);
  }
  return rows;
}
