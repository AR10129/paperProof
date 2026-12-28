// The text layer of a PDF as words with their places, in points from the top left of the page as it is shown.
import type { PDFDocumentProxy, PDFPageProxy } from "pdfjs-dist";

export type Word = [text: string, x0: number, y0: number, x1: number, y1: number];
export interface PageWords {
  page_no: number;
  width: number;
  height: number;
  words: Word[];
}

/** pdf.js gives the width of a run of text, not of its words: share it out by how wide letters usually are. */
const wide = (c: string) => (/[ijlt.,:;'|!()[\]I]/.test(c) ? 0.5 : c === " " ? 0.5 : /[mwMW@%]/.test(c) ? 1.5 : /[A-Z]/.test(c) ? 1.2 : 1);

export async function pageWords(page: PDFPageProxy): Promise<PageWords> {
  const view = page.getViewport({ scale: 1 });
  const { items, styles } = await page.getTextContent();
  const words: Word[] = [];
  let joins = false; // the last word touches the end of its run, so the next run can go on with it
  for (const it of items) {
    if (!("str" in it) || !it.str) continue;
    const [a, b, c, d, e, f] = view.transform;
    const [, , t2, t3, t4, t5] = it.transform;
    const t0 = it.transform[0], t1 = it.transform[1];
    const slope = b * t0 + d * t1;
    const along = a * t0 + c * t1;
    const h = Math.hypot(a * t2 + c * t3, b * t2 + d * t3);
    if (!h || along <= 0 || Math.abs(slope) > 0.1 * along) continue; // upright text only
    const x = a * t4 + c * t5 + e, y = b * t4 + d * t5 + f;
    const font = styles[it.fontName];
    const y0 = y - h * (font?.ascent || 0.8), y1 = y - h * (font?.descent || -0.2);
    const chars = [...it.str];
    const unit = it.width / chars.reduce((n, ch) => n + wide(ch), 0);
    let at = x, word = "", from = x;
    const last = words.at(-1);
    const goesOn = joins && last && Math.abs(last[4] - y1) < 0.2 * h && Math.abs(x - last[3]) < 0.12 * h && chars[0].trim() !== "";
    let first = true;
    const end = () => {
      if (word) {
        if (first && goesOn) {
          last[0] += word;
          last[3] = at;
        } else words.push([word, from, y0, at, y1]);
        first = false;
      }
      word = "";
    };
    for (const ch of chars) {
      if (ch.trim() === "") {
        end();
        first = false;
        at += wide(ch) * unit;
        from = at;
      } else {
        word += ch;
        at += wide(ch) * unit;
      }
    }
    joins = word !== "" && !it.hasEOL;
    end();
  }
  return { page_no: page.pageNumber, width: view.width, height: view.height, words };
}

export async function documentWords(pdf: PDFDocumentProxy): Promise<PageWords[]> {
  const out: PageWords[] = [];
  for (let n = 1; n <= pdf.numPages; n++) out.push(await pageWords(await pdf.getPage(n)));
  return out;
}
