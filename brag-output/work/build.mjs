// Turns the StyleSheet in mobile/App.tsx into CSS and writes index.html around the scenes.
import { readFileSync, writeFileSync } from 'fs';
const src = readFileSync(new URL('../../mobile/App.tsx', import.meta.url), 'utf8');
const lit = (re) => { const m = src.match(re); if (!m) throw new Error('App.tsx changed: ' + re); return m[1]; };
const C = eval('(' + lit(/const C = (\{[\s\S]*?\n\});/) + ')');
const F = eval('(' + lit(/const F = (\{[\s\S]*?\n\});/) + ')');
const styles = new Function('C', 'F', 'return ' + lit(/StyleSheet\.create\((\{[\s\S]*\})\);/))(C, F);
const path = (n) => lit(new RegExp(`const ${n} = '([^']+)'`));
const kebab = (k) => k.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase());
const unitless = new Set(['flex', 'opacity', 'flexShrink']);
const css = Object.entries(styles).map(([name, s]) => {
  const out = [];
  for (const [k, v] of Object.entries(s)) {
    const px = typeof v === 'number' && !unitless.has(k) ? v + 'px' : v;
    if (/^shadow|^elevation$/.test(k)) continue;
    if (k === 'paddingHorizontal') out.push(`padding-left:${px};padding-right:${px}`);
    else if (k === 'paddingVertical') out.push(`padding-top:${px};padding-bottom:${px}`);
    else if (k === 'marginHorizontal') out.push(`margin-left:${px};margin-right:${px}`);
    else if (/^border(Top|Bottom)?Width$/.test(k)) out.push(`${kebab(k)}:${px};${kebab(k.replace('Width', 'Style'))}:solid`);
    else if (k === 'fontFamily') out.push(`font-family:${v}`);
    else out.push(`${kebab(k)}:${px}`);
  }
  return `.${name}{${out.join(';')}}`;
}).join('\n');
const fonts = Object.values(F).map((f) => `@font-face{font-family:${f};src:url(fonts/${f}.ttf)}`).join('\n');
const html = readFileSync(new URL('scenes.html', import.meta.url), 'utf8')
  .replace('/*APP*/', () => fonts + '\n' + css)
  .replace('/*DATA*/', () => `const STAR=${JSON.stringify(path('STAR'))},SPARK=${JSON.stringify(path('SPARK'))},PLUS=${JSON.stringify(path('PLUS'))},EXAMPLES=${JSON.stringify(eval(lit(/const EXAMPLES = (\[.*?\]);/)))};`);
writeFileSync(new URL('index.html', import.meta.url), html);
