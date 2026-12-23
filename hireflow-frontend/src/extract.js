import * as pdfjs from 'pdfjs-dist';
import worker from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import mammoth from 'mammoth';
pdfjs.GlobalWorkerOptions.workerSrc = worker;

export async function extractText(file) {
  if (file.size > 5 * 1024 * 1024) throw new Error('File is over 5 MB. Upload a smaller one.');
  const name = file.name.toLowerCase();
  const buffer = await file.arrayBuffer();
  if (name.endsWith('.docx')) return (await mammoth.extractRawText({ arrayBuffer: buffer })).value;
  if (!name.endsWith('.pdf')) throw new Error('Upload a PDF or DOCX file.');
  const pdf = await pdfjs.getDocument({ data: buffer }).promise;
  let text = '';
  for (let i = 1; i <= pdf.numPages; i++) {
    const { items } = await (await pdf.getPage(i)).getTextContent();
    text += items.map((t) => t.str + (t.hasEOL ? '\n' : ' ')).join('') + '\n';
  }
  return text;
}
