import { useMemo, useState } from "react"
import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnFiltersState,
  type SortingState,
} from "@tanstack/react-table"
import type { Document } from "../../api/types"
import { Badge, Button, Input, Select } from "../ui/Primitives"
import { statusTone } from "../../lib/status"
import { enumLabel } from "../../lib/labels"

const column = createColumnHelper<Document>()

/** The filter value meaning "belongs to no lecture edition at all". */
const UNFILED = "__none__"

export function DocumentTable({
  documents,
  onIngest,
  onDelete,
}: {
  documents: Document[]
  onIngest: (document: Document) => void
  onDelete: (document: Document) => void
}) {
  const [sorting, setSorting] = useState<SortingState>([
    { id: "created_at", desc: true },
  ])
  const [columnFilters, setColumnFilters] = useState<ColumnFiltersState>([])
  const [search, setSearch] = useState("")

  const columns = useMemo(
    () => [
      column.accessor("title", {
        header: "Title",
        size: 420,
        minSize: 160,
        cell: (info) => (
          <span className="block truncate" title={info.getValue()}>
            {info.getValue()}
          </span>
        ),
      }),
      column.accessor("source_type", {
        header: "Type",
        size: 150,
        minSize: 90,
        cell: (info) => (
          <span className="text-xs text-[var(--color-ink-muted)]">
            {enumLabel(info.getValue())}
          </span>
        ),
      }),
      column.accessor((row) => row.edition_label ?? "", {
        id: "edition_label",
        header: "Edition",
        size: 230,
        minSize: 110,
        // "In no edition" has to match the empty string, which the built-in
        // string filters treat as "no filter at all"
        filterFn: (row, columnId, value: string) => {
          const label = String(row.getValue(columnId) ?? "")
          return value === UNFILED ? label === "" : label.includes(value)
        },
        cell: (info) => (
          <span
            className="block truncate text-xs text-[var(--color-ink-muted)]"
            title={info.getValue() || undefined}
          >
            {info.getValue() || "-"}
          </span>
        ),
      }),
      column.accessor("status", {
        header: "Status",
        size: 110,
        minSize: 90,
        cell: (info) => (
          <Badge tone={statusTone(info.getValue())}>{info.getValue()}</Badge>
        ),
      }),
      column.accessor("created_at", {
        header: "Added",
        size: 110,
        minSize: 90,
        cell: (info) => (
          <span className="text-xs text-[var(--color-ink-muted)]">
            {info.getValue().slice(0, 10)}
          </span>
        ),
      }),
      column.display({
        id: "actions",
        header: "",
        size: 130,
        minSize: 110,
        enableResizing: false,
        cell: ({ row }) => (
          <div className="flex justify-end gap-0.5 whitespace-nowrap">
            {row.original.status !== "done" && (
              <Button variant="ghost" onClick={() => onIngest(row.original)}>
                Ingest
              </Button>
            )}
            <button
              onClick={() => onDelete(row.original)}
              title="Delete this document and its chunks"
              className="rounded-md px-2 py-1 text-xs text-[var(--color-ink-muted)] hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/40 dark:hover:text-red-400"
            >
              Delete
            </button>
          </div>
        ),
      }),
    ],
    [onIngest, onDelete],
  )

  const table = useReactTable({
    data: documents,
    columns,
    state: { sorting, columnFilters, globalFilter: search },
    onSortingChange: setSorting,
    onColumnFiltersChange: setColumnFilters,
    onGlobalFilterChange: setSearch,
    // Titles only. Matching every column would make a search for "done"
    // return everything that happens to be ingested
    globalFilterFn: (row, _columnId, value: string) =>
      row.original.title.toLowerCase().includes(String(value).toLowerCase()),
    columnResizeMode: "onChange",
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
  })

  // Only values actually present, so no filter can produce an empty list
  const options = useMemo(() => {
    const types = new Set<string>()
    const editions = new Set<string>()
    const statuses = new Set<string>()
    for (const document of documents) {
      types.add(document.source_type)
      statuses.add(document.status)
      for (const label of (document.edition_label ?? "").split("; ")) {
        if (label) editions.add(label)
      }
    }
    return {
      types: [...types].sort(),
      editions: [...editions].sort(),
      statuses: [...statuses].sort(),
    }
  }, [documents])

  const filterOf = (id: string) => (table.getColumn(id)?.getFilterValue() as string) ?? ""
  const setFilter = (id: string, value: string) =>
    table.getColumn(id)?.setFilterValue(value || undefined)

  const rows = table.getRowModel().rows
  const filtering = Boolean(search || columnFilters.length)

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search titles"
          className="!w-56"
        />
        <Select
          value={filterOf("source_type")}
          onChange={(event) => setFilter("source_type", event.target.value)}
          className="!w-40"
        >
          <option value="">All types</option>
          {options.types.map((value) => (
            <option key={value} value={value}>
              {enumLabel(value)}
            </option>
          ))}
        </Select>
        <Select
          value={filterOf("edition_label")}
          onChange={(event) => setFilter("edition_label", event.target.value)}
          className="!w-52"
        >
          <option value="">All editions</option>
          <option value={UNFILED}>No edition</option>
          {options.editions.map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </Select>
        <Select
          value={filterOf("status")}
          onChange={(event) => setFilter("status", event.target.value)}
          className="!w-36"
        >
          <option value="">All statuses</option>
          {options.statuses.map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </Select>
        {filtering && (
          <Button
            variant="ghost"
            onClick={() => {
              setSearch("")
              setColumnFilters([])
            }}
          >
            Clear
          </Button>
        )}
        <span className="ml-auto text-xs text-[var(--color-ink-muted)]">
          {rows.length === documents.length
            ? `${documents.length} documents`
            : `${rows.length} of ${documents.length}`}
        </span>
      </div>

      <div className="overflow-x-auto rounded-[var(--radius-card)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)]">
        <table
          className="text-sm"
          style={{ width: table.getCenterTotalSize(), minWidth: "100%" }}
        >
          <thead className="bg-[var(--color-accent-soft)] text-[13px] tracking-[0.04em] text-[var(--color-ink-muted)] uppercase">
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => (
                  <th
                    key={header.id}
                    style={{ width: header.getSize() }}
                    className="relative px-3.5 py-2.5 text-left font-medium select-none"
                  >
                    <button
                      onClick={header.column.getToggleSortingHandler()}
                      disabled={!header.column.getCanSort()}
                      className="inline-flex items-center gap-1 hover:text-[var(--color-accent)] disabled:cursor-default"
                    >
                      {flexRender(header.column.columnDef.header, header.getContext())}
                      <span className="text-[0.65rem]">
                        {{ asc: "▲", desc: "▼" }[header.column.getIsSorted() as string] ??
                          ""}
                      </span>
                    </button>

                    {header.column.getCanResize() && (
                      // Sits on the column edge. `touch-none` stops the drag
                      // being read as a scroll gesture on a trackpad
                      <span
                        onMouseDown={header.getResizeHandler()}
                        onTouchStart={header.getResizeHandler()}
                        className={`absolute top-0 right-0 h-full w-1.5 cursor-col-resize touch-none select-none ${
                          header.column.getIsResizing()
                            ? "bg-[var(--color-accent)]"
                            : "hover:bg-[var(--color-accent)]/40"
                        }`}
                      />
                    )}
                  </th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr
                key={row.id}
                className="border-t border-[var(--color-border-subtle)] hover:bg-[var(--color-accent-soft)]/40"
              >
                {row.getVisibleCells().map((cell) => (
                  <td
                    key={cell.id}
                    style={{ width: cell.column.getSize() }}
                    className="overflow-hidden px-3.5 py-2"
                  >
                    {flexRender(cell.column.columnDef.cell, cell.getContext())}
                  </td>
                ))}
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td
                  colSpan={columns.length}
                  className="px-3 py-6 text-center text-sm text-[var(--color-ink-muted)]"
                >
                  {documents.length === 0
                    ? "Nothing uploaded yet."
                    : "No document matches these filters."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
