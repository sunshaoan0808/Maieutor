// Toast UI's WYSIWYG converter cannot parse inline HTML comments. Its native
// inline widgets keep task associations attached to the text through edits,
// moves and undo without exposing the backend marker in the document UI.
export const taskMarkerRule = /mnemox-task:\d+:v\d+/
const markers = /(`+).*?\1|<!--\s*task:(\d+):v(\d+)\s*-->/g
const wrapped = /\$\$widget0 mnemox-task:(\d+):v(\d+)\$\$/g

export function toEditorMarkdown(markdown: string): string {
  // Code examples remain literal; metadata outside code is an opaque widget.
  let fence: string | null = null
  return markdown.split('\n').map(line => {
    const match = /^\s{0,3}(`{3,}|~{3,})/.exec(line)
    if (match) {
      if (!fence) fence = match[1]
      else if (match[1][0] === fence[0] && match[1].length >= fence.length) fence = null
      return line
    }
    if (fence) return line
    return line.replace(markers, (marker, code: string | undefined, id: string, version: string) => code ? marker : `$$widget0 mnemox-task:${id}:v${version}$$`)
  }).join('\n')
}

export function fromEditorMarkdown(markdown: string): string {
  return markdown.replace(wrapped, '<!-- task:$1:v$2 -->')
}

export function taskMarkerDOM(): HTMLElement {
  const span = document.createElement('span')
  span.hidden = true
  span.setAttribute('aria-hidden', 'true')
  return span
}
