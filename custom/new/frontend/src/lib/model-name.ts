// "nvidia/nemotron-3.5-super-vl-120b-a12b" -> "Nemotron 3.5 Super"; "qwen3.5:4b" -> "Qwen3.5 4B"
// (moved here from InputArea on 2026-11-25 so the new chat header can show it too)
export function prettyModel(id: string): string {
  if (!id) return 'No model';
  const name = id.includes('/') ? id.split('/').pop()! : id;
  const words = name.replace(':', '-').split('-')
    .filter((w) => !/^(vl|a\d+b|instruct|it)$/i.test(w) && !(/^\d+b$/i.test(w) && id.includes('/')));
  return words.map((w) => (/^\d+b$/i.test(w) ? w.toUpperCase() : w.charAt(0).toUpperCase() + w.slice(1))).join(' ');
}
