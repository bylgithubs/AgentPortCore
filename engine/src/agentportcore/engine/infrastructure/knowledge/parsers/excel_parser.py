from __future__ import annotations

from agentportcore.engine.infrastructure.observability.otel_tracer import traced

class ExcelParser:
    supported_extensions = [".xlsx", ".xls"]

    @traced("parser.excel", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        try:
            import openpyxl
        except ImportError:
            try:
                import pandas as pd
                return self._parse_via_pandas(file_path)
            except ImportError:
                try:
                    from xlrd import open_workbook
                    return self._parse_via_xlrd(file_path)
                except ImportError:
                    raise RuntimeError(
                        f"Excel parsing requires openpyxl, pandas, or xlrd. Install with: pip install openpyxl"
                    )

        return self._parse_via_openpyxl(file_path)

    def _parse_via_openpyxl(self, file_path: str) -> str:
        import openpyxl

        try:
            wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        except Exception as exc:
            raise RuntimeError(f"Failed to open Excel {file_path}: {exc}") from exc

        sections: list[str] = []

        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_data: list[list[str]] = []

            for row in ws.iter_rows(values_only=True):
                cells = [str(c).strip() if c is not None else "" for c in row]
                if any(cells):
                    rows_data.append(cells)

            if not rows_data:
                continue

            max_cols = max(len(r) for r in rows_data)
            normalized = [r + [""] * (max_cols - len(r)) for r in rows_data]

            md_lines: list[str] = [f"## Sheet: {sheet_name}", ""]
            md_lines.append("| " + " | ".join(normalized[0]) + " |")
            md_lines.append("| " + " | ".join(["---"] * max_cols) + " |")
            for row in normalized[1:]:
                md_lines.append("| " + " | ".join(row) + " |")

            sections.append("\n".join(md_lines))

        wb.close()
        return "\n\n".join(sections)

    def _parse_via_pandas(self, file_path: str) -> str:
        import pandas as pd

        try:
            sheets = pd.read_excel(file_path, sheet_name=None)
        except Exception as exc:
            raise RuntimeError(f"Failed to read Excel via pandas {file_path}: {exc}") from exc

        sections: list[str] = []
        for sheet_name, df in sheets.items():
            if df.empty:
                continue
            md = df.to_markdown(index=False)
            sections.append(f"## Sheet: {sheet_name}\n\n{md}")

        return "\n\n".join(sections)

    def _parse_via_xlrd(self, file_path: str) -> str:
        from xlrd import open_workbook

        try:
            wb = open_workbook(file_path)
        except Exception as exc:
            raise RuntimeError(f"Failed to open Excel via xlrd {file_path}: {exc}") from exc

        sections: list[str] = []
        for sheet_idx in range(wb.nsheets):
            ws = wb.sheet_by_index(sheet_idx)
            if ws.nrows == 0:
                continue

            rows_data: list[list[str]] = []
            for r in range(ws.nrows):
                cells = [str(ws.cell_value(r, c)).strip() for c in range(ws.ncols)]
                if any(cells):
                    rows_data.append(cells)

            if not rows_data:
                continue

            max_cols = max(len(r) for r in rows_data)
            normalized = [r + [""] * (max_cols - len(r)) for r in rows_data]

            md_lines: list[str] = [f"## Sheet: {ws.name}", ""]
            md_lines.append("| " + " | ".join(normalized[0]) + " |")
            md_lines.append("| " + " | ".join(["---"] * max_cols) + " |")
            for row in normalized[1:]:
                md_lines.append("| " + " | ".join(row) + " |")

            sections.append("\n".join(md_lines))

        return "\n\n".join(sections)