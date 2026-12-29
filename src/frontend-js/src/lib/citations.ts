import { visit } from "unist-util-visit"
import type { Root, Element, Text } from "hast"

/** `[S1]`, `[S12]`. The number is the 1-based index into a turn's sources. */
const CITATION = /\[S(\d+)\]/g

/**
 * Turns every `[S1]` in rendered output into a button.
 *
 * Runs on the parsed tree rather than the markdown source, so a citation
 * written inside a code span or fence stays literal text. That matters here:
 * answers about the prompt format quote `[S1]` as an example.
 *
 * The button carries the number in `data-citation`; the component reads it
 * from the click rather than this plugin holding a callback, which keeps the
 * plugin free of React.
 */
export function rehypeCitations() {
  return (tree: Root) => {
    visit(tree, "text", (node: Text, index, parent) => {
      if (!parent || index === undefined) return
      // `code` covers both an inline span and the contents of a fence
      if (parent.type === "element" && (parent as Element).tagName === "code") return
      if (!CITATION.test(node.value)) return
      CITATION.lastIndex = 0

      const pieces: (Text | Element)[] = []
      let at = 0
      for (const match of node.value.matchAll(CITATION)) {
        const start = match.index ?? 0
        if (start > at) {
          pieces.push({ type: "text", value: node.value.slice(at, start) })
        }
        pieces.push({
          type: "element",
          tagName: "button",
          properties: {
            type: "button",
            dataCitation: match[1],
            className: ["citation-link"],
            title: `Open source ${match[1]}`,
          },
          children: [{ type: "text", value: match[0] }],
        })
        at = start + match[0].length
      }
      if (at < node.value.length) {
        pieces.push({ type: "text", value: node.value.slice(at) })
      }

      parent.children.splice(index, 1, ...pieces)
      // Skip what was just inserted, otherwise the visitor walks into it
      return index + pieces.length
    })
  }
}
