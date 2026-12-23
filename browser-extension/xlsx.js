/* Чтение XLSX без библиотек: файл — это zip с XML внутри.
 *
 * readXlsx(buffer) → [{ name, rows: [{ number, cells: { A: { text, link } } }] }]
 * Берёт значения ячеек и ссылки внутри них: в «Article draft link» у продавцов
 * часто стоит название документа, а сам адрес — в ссылке ячейки.
 */
"use strict";

async function unzip(buffer) {
  const view = new DataView(buffer);
  let end = buffer.byteLength - 22;
  while (end >= 0 && view.getUint32(end, true) !== 0x06054b50) end -= 1;
  if (end < 0) throw new Error("Google отдал не таблицу");
  const files = new Map();
  let at = view.getUint32(end + 16, true);
  for (let left = view.getUint16(end + 10, true); left > 0; left -= 1) {
    const method = view.getUint16(at + 10, true);
    const size = view.getUint32(at + 20, true);
    const nameLength = view.getUint16(at + 28, true);
    const local = view.getUint32(at + 42, true);
    const name = new TextDecoder().decode(new Uint8Array(buffer, at + 46, nameLength));
    const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
    files.set(name, { method, bytes: new Uint8Array(buffer, start, size) });
    at += 46 + nameLength + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
  }
  return async function (name) {
    const file = files.get(name);
    if (!file) return null;
    const body = new Blob([file.bytes]).stream();
    const stream = file.method === 8 ? body.pipeThrough(new DecompressionStream("deflate-raw")) : body;
    return new DOMParser().parseFromString(await new Response(stream).text(), "application/xml");
  };
}

function tags(node, name) {
  return node ? [...node.getElementsByTagNameNS("*", name)] : [];
}

function relations(doc) {
  return new Map(tags(doc, "Relationship").map((r) => [r.getAttribute("Id"), r.getAttribute("Target")]));
}

function relationId(node) {
  return node.getAttributeNS("http://schemas.openxmlformats.org/officeDocument/2006/relationships", "id");
}

async function readXlsx(buffer) {
  const open = await unzip(buffer);
  const strings = tags(await open("xl/sharedStrings.xml"), "si").map((si) =>
    tags(si, "t").map((t) => t.textContent).join("")
  );
  const targets = relations(await open("xl/_rels/workbook.xml.rels"));
  const result = [];
  for (const sheet of tags(await open("xl/workbook.xml"), "sheet")) {
    // Google пишет путь от папки xl, другие программы — от корня архива.
    const path = targets.get(relationId(sheet)).replace(/^\/xl\//, "");
    const doc = await open("xl/" + path);
    const parts = path.split("/");
    const file = parts.pop();
    const links = relations(await open(["xl", ...parts, "_rels", file + ".rels"].join("/")));
    const linkAt = new Map(
      tags(doc, "hyperlink").map((h) => [h.getAttribute("ref"), links.get(relationId(h)) || ""])
    );
    const rows = tags(doc, "row").map((row) => {
      const cells = {};
      for (const cell of tags(row, "c")) {
        const ref = cell.getAttribute("r");
        const value = tags(cell, "v")[0];
        let text = value ? value.textContent : tags(cell, "t").map((t) => t.textContent).join("");
        if (cell.getAttribute("t") === "s" && value) text = strings[Number(text)] || "";
        if (text) cells[ref.replace(/\d+/g, "")] = { text, link: linkAt.get(ref) || "" };
      }
      return { number: Number(row.getAttribute("r")), cells };
    });
    result.push({ name: sheet.getAttribute("name"), rows: rows.filter((r) => Object.keys(r.cells).length) });
  }
  return result;
}
