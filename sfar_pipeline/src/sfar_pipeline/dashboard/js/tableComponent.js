/** Accessible sortable table component + CSV exporter following Modern Web Guidance. */

import { escapeHtml } from "./api.js";

const _collator = new Intl.Collator("en-IN", { numeric: true, sensitivity: "base" });

export function attachTableSort(tableEl) {
  const thead = tableEl.querySelector("thead");
  const tbody = tableEl.querySelector("tbody");
  if (!thead || !tbody) return;

  const headers = [...thead.querySelectorAll("th[scope='col']")];
  headers.forEach((th, colIndex) => {
    const btn = th.querySelector("button.sort-btn");
    if (!btn) return;
    btn.addEventListener("click", () => {
      const current = th.getAttribute("aria-sort");
      const next = current === "ascending" ? "descending" : "ascending";
      headers.forEach((h) => h.setAttribute("aria-sort", h === th ? next : "none"));

      const rows = [...tbody.rows];
      rows.sort((a, b) => {
        const aCell = a.cells[colIndex];
        const bCell = b.cells[colIndex];
        const aNum = aCell?.dataset.sortNum;
        const bNum = bCell?.dataset.sortNum;
        let cmp = 0;
        if (aNum !== undefined && bNum !== undefined && aNum !== "" && bNum !== "") {
          cmp = Number(aNum) - Number(bNum);
        } else {
          const av = (aCell?.dataset.sortVal ?? aCell?.textContent ?? "").trim();
          const bv = (bCell?.dataset.sortVal ?? bCell?.textContent ?? "").trim();
          cmp = _collator.compare(av, bv);
        }
        return next === "ascending" ? cmp : -cmp;
      });

      const useMoveBefore = typeof tbody.moveBefore === "function";
      for (const row of rows) {
        if (useMoveBefore) {
          tbody.moveBefore(row, null);
        } else {
          tbody.appendChild(row);
        }
      }
    });
  });
}

export function exportRowsToCsv(filename, columns, rows) {
  const esc = (v) => {
    const s = String(v ?? "");
    return s.includes(",") || s.includes('"') || s.includes("\n")
      ? `"${s.replaceAll('"', '""')}"`
      : s;
  };
  const lines = [
    columns.map(esc).join(","),
    ...rows.map((r) => r.map(esc).join(",")),
  ];
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function buildSortableTableHtml({ id, caption, columns, rowsHtml }) {
  const thHtml = columns.map((col) => {
    const cls = col.numeric ? "num-col" : "";
    if (!col.sortable) {
      return `<th scope="col" class="${cls}">${escapeHtml(col.label)}</th>`;
    }
    return `
      <th scope="col" class="${cls}" aria-sort="none">
        <button type="button" class="sort-btn">
          <span>${escapeHtml(col.label)}</span>
          <span class="sort-ind" aria-hidden="true"></span>
        </button>
      </th>
    `;
  }).join("");

  return `
    <div class="table-scroll-region" role="region" aria-label="${escapeHtml(caption)}" tabindex="0">
      <table id="${escapeHtml(id)}" class="data-table">
        <thead><tr>${thHtml}</tr></thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
  `;
}
