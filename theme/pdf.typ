// The look of the posts' PDFs: a two-column A4 paper, much like ICML's. pdf.py
// turns a post into calls to the functions below.

#import "@preview/mitex:0.2.8": mi, mitex  // LaTeX maths

#let ink = rgb("#111111")
#let muted = rgb("#555555")
#let faint = rgb("#8F8F8F")
#let rule = rgb("#DDDDDD")
#let serif = "NCM Book"  // in fonts/
#let mono = "IBM Plex Mono"

#let size = 9.5pt
#let hair(color) = 0.5pt + color
#let leading(size, height) = size * (height - 0.68)  // line height, less the capitals

// ── Page ────────────────────────────────────────────────────────────────────

#let plain(body) = { set par(first-line-indent: 0pt); body }

#let paper(
  title: none, plain-title: "", label: none, subtitle: none, author: none,
  details: none, url: none, abstract: none, lead: none, date: none, body,
) = {
  set document(title: plain-title, author: if author == none { () } else { author }, date: date)
  set page(
    paper: "a4",
    columns: 2,
    margin: (x: 17mm, top: 26mm, bottom: 29mm),
    footer: align(center, text(9pt, context counter(page).display())),
  )
  set columns(gutter: 0.25in)
  set text(font: serif, size: size, fill: ink, lang: "en", number-type: "lining")
  set par(justify: true, leading: leading(size, 1.34), spacing: leading(size, 1.34), first-line-indent: 1.2em)
  show math.equation: set text(font: "New Computer Modern Math", weight: 450)
  show math.equation.where(block: true): set block(above: 1.3em, below: 1.3em)
  // one too wide for the column is shrunk to fit
  show math.equation.where(block: true): it => layout(column => {
    let fit = column.width / measure(it).width
    if fit < 1 { set text(size: 1em * fit); it } else { it }
  })
  // as in LaTeX: | is an ordinary symbol, and only \mid is spaced as a relation
  show math.equation: it => { show "|": math.class("normal", sym.bar.v); it }

  set heading(numbering: "1.1")
  show heading: it => {
    let (size, above, below) = ((11pt, 17pt, 10pt), (10pt, 15pt, 9pt), (9.5pt, 13pt, 8pt)).at(calc.min(it.level, 3) - 1)
    block(above: above, below: below, sticky: true, text(size, weight: 600, hyphenate: false, {
      if it.numbering != none { counter(heading).display(it.numbering) + h(1em) }
      it.body
    }))
  }

  set footnote.entry(separator: line(length: 100%, stroke: hair(rule)), clearance: 10pt, gap: 4pt)
  show footnote: set text(weight: 600)
  show footnote.entry: it => {
    set text(8pt)
    set par(leading: leading(8pt, 1.4), justify: false, first-line-indent: 0pt)
    let number = counter(footnote).at(it.note.location()).first()
    grid(columns: (1.6em, 1fr), text(weight: 600, super(str(number))), it.note.body)
  }

  set strong(delta: 200)
  show selector.or(list, enum): set block(above: 11pt, below: 13pt)
  set list(marker: ([•], [–]), indent: 0.4em, body-indent: 0.6em, spacing: leading(size, 1.75))
  set enum(indent: 0.4em, body-indent: 0.6em, spacing: leading(size, 1.75))
  set figure.caption(position: bottom)
  show figure: set block(breakable: false)

  // the title and abstract span both columns
  place(top + center, scope: "parent", float: true, clearance: 16pt, {
    set par(justify: false, first-line-indent: 0pt)
    if label != none { block(below: 11pt, text(9pt, muted, style: "italic", label)) }
    block(below: 11pt, text(20pt, title))
    if subtitle != none { block(width: 80%, below: 14pt, text(11pt, muted, style: "italic", subtitle)) }
    if author != none { block(below: 9pt, text(11pt, author)) }
    if details != none { block(below: 8pt, text(8.5pt, muted, details)) }
    if url != none { block(text(8pt, muted, url)) }
    if lead != none { block(width: 75%, above: 16pt, lead) }
    if abstract != none {
      set text(9pt)
      set par(justify: true, leading: leading(9pt, 1.45))
      block(above: 16pt, below: 8pt, text(weight: 600, tracking: 0.04em, smallcaps[Abstract]))
      block(width: 82%, align(left, abstract))
    }
    block(above: 16pt, line(length: 100%, stroke: hair(ink)))
  })
  body
}

// ── Text ────────────────────────────────────────────────────────────────────

#let anchor(name) = [#metadata(none)#std.label(name)]
// a link to the web, with its number in the list of links at the end
#let ext(url, number, body) = [#link(url, underline(stroke: hair(faint), offset: 2pt, body))~#link(std.label("link-" + str(number)))[\[#number\]]]
#let code(it) = text(font: mono, size: 0.82em, it)

// ── Blocks ──────────────────────────────────────────────────────────────────

// a block's text size, or the text's own inside a note, which is set smaller
#let in-note(size) = calc.min(size, if text.size <= 8pt { text.size } else { size })

#let fig(body, caption: none, float: true) = figure(
  placement: if float { auto },
  kind: "figure", supplement: none, numbering: none,
  block(width: 100%, above: 10pt, below: 10pt, align(left, {
    block(width: 100%, inset: 4pt, stroke: hair(rule), below: 7pt, align(center, body))
    if caption != none { text(8pt, muted, plain(caption)) }
  })),
)

// An image at its own size, or as large as fits.
#let pic(path) = layout(space => {
  let own = measure(image(path))
  image(path, width: own.width * calc.min(1, space.width / own.width, 70mm / own.height))
})

// An SVG with its labels set by Typst, which doesn't draw HTML inside SVGs.
// Each label is (x, y, width, height, unit => content) in the SVG's units.
#let diagram(svg, width, height, ..labels) = layout(space => {
  let unit = calc.min(0.58pt, space.width / width)
  box(width: width * unit, height: height * unit, align(top + left, {
    place(image(bytes(svg), format: "svg", width: width * unit))
    for (x, y, w, h, body) in labels.pos() {
      place(dx: x * unit, dy: y * unit, box(width: w * unit, height: h * unit, align(center + horizon, body(unit))))
    }
  }))
})
#let icon(svg, width) = box(baseline: 20%, image(bytes(svg), format: "svg", width: width))

#let theorem(kind, body) = block(
  width: 100%, above: 13pt, below: 13pt, inset: (y: 8pt), breakable: false,
  stroke: (top: hair(ink), bottom: hair(ink)),
  { set text(style: "italic") if kind == "thm"; plain(body) },
)
#let env-label(kind, body) = if kind in ("thm", "dfn") {
  text(style: "normal", weight: 600, body)
} else { text(style: "italic", body) }

#let proof(body) = block(width: 100%, above: 13pt, below: 13pt, plain(body))
#let qed = [#h(1em)#box()#h(1fr)#text(font: "New Computer Modern Math", sym.qed)]
#let step(number, summary, body) = {
  block(above: 10pt, below: 8pt, sticky: true, grid(columns: (2.4em, 1fr), text(muted, emph(number)), summary))
  block(inset: (left: 2.4em), below: 10pt, body)
}

#let details(summary, body) = {
  block(above: 13pt, below: 8pt, sticky: true, emph(summary))
  block(below: 13pt, plain(body))
}

#let quotation(body) = context {
  let size = in-note(10.5pt)
  block(
    above: 15pt, below: 15pt, inset: (x: 1.5em), breakable: false,
    { set par(justify: false, leading: leading(size, 1.45)); set text(size, style: "italic"); plain(body) },
  )
}
#let epigraph(body) = align(right, block(width: 60%, below: 16pt, align(left, quotation(body))))
#let divider = block(above: 16pt, below: 16pt, width: 100%, align(center, line(length: 30%, stroke: hair(rule))))
#let attribution(body) = block(above: 9pt, text(8.5pt, muted, style: "normal", body))

#let listing(lang, short: true, output: none, body) = {
  set par(justify: false, leading: leading(7pt, 1.5), first-line-indent: 0pt)
  set text(font: mono, size: 7pt, hyphenate: false)
  block(width: 100%, above: 13pt, below: 13pt, stroke: hair(rule), breakable: not short, {
    block(width: 100%, inset: (x: 8pt, y: 5pt), below: 0pt, sticky: true, stroke: (bottom: hair(rule)), text(6.5pt, muted, lang))
    block(width: 100%, inset: (x: 8pt, y: 8pt), above: 0pt, below: 0pt, body)
    if output != none {
      block(width: 100%, inset: (x: 8pt, y: 8pt), above: 0pt, stroke: (top: (paint: rule, thickness: 0.5pt, dash: "dashed")), text(muted, output))
    }
  })
}
// some systems list Plex Mono's medium weight as a family of its own
#let keyword(it) = text(font: ("IBM Plex Mono Medm", mono), weight: 500, it)
#let comment(it) = text(muted, style: "italic", it)

#let data-table(columns, aligns, header, ..cells) = context {
  set text(in-note(8.5pt), number-width: "tabular")
  set par(justify: false, first-line-indent: 0pt)
  block(above: 13pt, below: 13pt, table(
    columns: (1fr,) * columns, align: aligns, inset: (x: 8pt, y: 6pt),
    stroke: (_, y) => if y > 1 { (top: hair(rule)) },
    table.hline(stroke: hair(ink)),
    ..if header != () { (table.header(..header.map(c => text(muted, emph(c)))), table.hline(stroke: hair(ink))) },
    ..cells,
    table.hline(stroke: hair(ink)),
  ))
}

#let parallel(caption, ..columns) = block(
  width: 100%, above: 13pt, below: 13pt, inset: (y: 8pt), breakable: false,
  stroke: (top: hair(ink), bottom: hair(rule)),
  context {
    set text(in-note(9pt))
    set par(justify: false, first-line-indent: 0pt)
    if caption != none { block(below: 8pt, text(8pt, muted, emph(caption))) }
    grid(columns: (1fr,) * columns.pos().len(), gutter: 14pt, ..columns)
  },
)
#let dialogue(body) = block(above: 13pt, below: 13pt, { set par(spacing: 9pt); plain(body) })
#let speaker(body) = text(muted, emph(body))

#let links(..urls) = {
  heading(level: 1, numbering: none)[Links]
  set text(8pt, hyphenate: false)
  set par(justify: false, leading: leading(8pt, 1.35), first-line-indent: 0pt)
  for (i, url) in urls.pos().enumerate(start: 1) {
    // addresses can break after punctuation, or inside a very long word; lines break
    // between boxes without adding characters to an address copied from the PDF. They
    // break before a hyphen, as one at the end of a line is lost in copying
    let shown = url.matches(regex("-*[[:alnum:]]{1,20}[/._?&=#%+,:~]*|[^[:alnum:]]")).map(m => box(m.text)).join()
    block(above: 5pt, below: 5pt, grid(columns: (2.2em, 1fr), [#anchor("link-" + str(i))\[#i\]], link(url, shown)))
  }
}

#let revisions(..rows) = block(above: 18pt, width: 100%, inset: (top: 8pt), stroke: (top: hair(rule)), breakable: false, {
  set text(8pt, number-width: "tabular")
  set par(first-line-indent: 0pt)
  block(below: 8pt, text(muted, emph[Revisions]))
  grid(columns: (1.8em, 6.4em, 1fr), row-gutter: 6pt, column-gutter: 8pt, ..rows)
})
