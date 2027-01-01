// A post as a PDF: a two-column A4 paper, much like ICML's.

#import "common.typ": *

// \mathcal from the original Computer Modern; theme.css does the same for the site
#let cal(it) = text(font: "Computer Modern Symbol", math.cal(it))

// What pdf.py passes on. An editor's preview does without: there, diagrams lack their
// HTML labels, code isn't highlighted, and the title block says less.
#let site = json(bytes(sys.inputs.at("site", default: "{}")))
#let diagrams = state("diagrams", (:))  // image path → the diagram, labels and all
#let listings = state("listings", (:))  // language and code → its lines, highlighted

#let ink = rgb("#111111")
#let muted = rgb("#555555")
#let faint = rgb("#8F8F8F")
#let rule = rgb("#DDDDDD")
#let serif = "NCM Book"  // in fonts/
#let mono = "IBM Plex Mono"

#let size = 9.5pt
#let hair(color) = 0.5pt + color
#let leading(size, height) = size * (height - 0.68)  // line height, less the capitals
#let plain(body) = { set par(first-line-indent: 0pt); body }

// ── Text ────────────────────────────────────────────────────────────────────

// Front matter given as a string, its quotes curled and dashes joined like other text.
#let prose(it) = if type(it) != str { it } else {
  show regex("-{2,3}"): dashes => if dashes.text.len() == 2 [–] else [—]
  it.split("\"").map(part => part.split("'").map(text).join(smartquote(double: false))).join(smartquote())
}

// Web addresses are numbered, and listed at the end.
#let is-web(dest) = type(dest) == str and dest.starts-with(regex("https?://"))
#let addresses() = query(link).map(it => it.dest).filter(is-web).dedup()
#let online(path) = {
  let parts = site.url.split("/").slice(0, -1)
  if path.starts-with("/") { parts = parts.slice(0, 3) }
  for part in path.split("/") {
    if part == ".." { let _ = parts.pop() } else if part not in ("", ".") { parts.push(part) }
  }
  parts.join("/")
}
#let external(it) = if type(it.dest) != str { it } else if is-web(it.dest) {
  underline(stroke: hair(faint), offset: 2pt, it)
  context {
    let number = str(addresses().position(url => url == it.dest) + 1)
    [~#link(label("link-" + number))[\[#number\]]]
  }
} else if site.at("url", default: "") != "" and not it.dest.starts-with(regex("#|\w+:")) {
  link(online(it.dest), it.body)
} else { it.body }

#let links = context {
  let urls = addresses()
  if urls == () { return }
  heading(level: 1, numbering: none, outlined: false, bookmarked: true)[Links]
  set text(8pt, hyphenate: false)
  set par(justify: false, leading: leading(8pt, 1.35), first-line-indent: 0pt)
  for (i, url) in urls.enumerate(start: 1) {
    // addresses can break after punctuation, or inside a very long word; lines break
    // between boxes without adding characters to an address copied from the PDF. They
    // break before a hyphen, as one at the end of a line is lost in copying
    let shown = url.matches(regex("-*[[:alnum:]]{1,20}[/._?&=#%+,:~]*|[^[:alnum:]]")).map(m => box(m.text)).join()
    block(above: 5pt, below: 5pt, grid(
      columns: (2.2em, 1fr),
      [#metadata(none)#label("link-" + str(i))\[#i\]], link(url, shown),
    ))
  }
}

#let gloss(term, ..shown) = {
  let shown = shown.pos().at(0, default: term)
  let entry = site.at("terms", default: (:)).at(term, default: none)
  if entry == none { shown } else { link("../../glossary.html#g-" + entry, shown) }
}

// ── Blocks ──────────────────────────────────────────────────────────────────

// a block's text size, or the text's own inside a note, which is set smaller
#let in-note(size) = calc.min(size, if text.size <= 8pt { text.size } else { size })

#let fig(body, caption: none, framed: true, placement: none) = {
  let body = block(width: 100%, above: 1.2em, below: 1.2em, breakable: false, align(left, {
    if framed { block(width: 100%, inset: 4pt, stroke: hair(rule), below: 7pt, align(center, body)) } else { body }
    if caption != none { text(8pt, muted, plain(caption)) }
  }))
  if placement == none { body } else { place(placement, float: true, body) }
}

// An image at its own size, or as large as fits.
#let pic(it) = layout(space => {
  let own = measure(it)
  scale(100% * calc.min(1, space.width / own.width, 70mm / own.height), reflow: true, it)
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

#let qed = [#h(1em)#box()#h(1fr)#text(font: "New Computer Modern Math", sym.qed)]
#let environment(it) = {
  let class = env-class(it)
  set align(start)  // figures are centred
  set figure(placement: none)
  if class == "pf" {
    counter("step").update(0)
    block(width: 100%, above: 13pt, below: 13pt, plain[#emph(env-name(it)) #it.body#qed])
  } else {
    let name = if class == "rmk" { emph(env-name(it)) } else { text(style: "normal", weight: 600, env-name(it)) }
    block(
      width: 100%, above: 13pt, below: 13pt, inset: (y: 8pt), breakable: false,
      stroke: (top: hair(ink), bottom: hair(ink)),
      { set text(style: "italic") if class == "thm"; plain[#name #it.body] },
    )
  }
}
#let step(..args) = {
  let (summary, body) = titled(args, [Step])
  counter("step").step()
  let number = context counter("step").display("(i)")
  block(above: 10pt, below: 8pt, sticky: true, grid(columns: (2.4em, 1fr), text(muted, emph(number)), summary))
  block(inset: (left: 2.4em), below: 10pt, body)
}

#let details(..args) = {
  let (summary, body) = titled(args, [Details])
  set figure(placement: none)
  block(above: 13pt, below: 8pt, sticky: true, emph(summary))
  block(below: 13pt, plain(body))
}

#let quotation(body, by: none) = context {
  let size = in-note(10.5pt)
  block(above: 15pt, below: 15pt, inset: (x: 1.5em), breakable: false, {
    set par(justify: false, leading: leading(size, 1.45))
    set text(size, style: "italic")
    plain(body)
    if by != none { block(above: 9pt, text(8.5pt, muted, style: "normal")[— #by]) }
  })
}
#let epigraph(attribution: none, body) = align(right, block(
  width: 60%, below: 16pt, align(left, quotation(body, by: attribution)),
))
#let divider = block(above: 16pt, below: 16pt, width: 100%, align(center, line(length: 30%, stroke: hair(rule))))

// some systems list Plex Mono's medium weight as a family of its own
#let keyword(it) = text(font: ("IBM Plex Mono Medm", mono), weight: 500, it)
#let comment(it) = text(muted, style: "italic", it)

// A line of code too long for the column wraps, indented past its own start.
#let code-line(source, shown) = if source.trim() == "" { par(box(height: measure("X").height)) } else {
  let indent = source.len() - source.trim(" ", at: start).len()
  par(hanging-indent: (indent + 2) * 0.6em, shown)
}
#let listing(code, output: none) = context {
  let lang = code.at("lang", default: none)
  let source = code.text.split("\n")
  let shown = listings.get().at(if lang == none { "" } else { lang } + "\n" + code.text, default: source)
  set text(font: mono, size: 7pt, hyphenate: false, style: "normal")
  set par(justify: false, leading: leading(7pt, 1.5), spacing: leading(7pt, 1.5), first-line-indent: 0pt)
  block(width: 100%, above: 13pt, below: 13pt, stroke: hair(rule), breakable: source.len() > 45, {
    block(
      width: 100%, inset: (x: 8pt, y: 5pt), below: 0pt, sticky: true, stroke: (bottom: hair(rule)),
      text(6.5pt, muted, if lang == none { "text" } else { lang }),
    )
    block(width: 100%, inset: 8pt, above: 0pt, below: 0pt, source.zip(shown).map(line => code-line(..line)).join())
    if output != none {
      block(
        width: 100%, inset: 8pt, above: 0pt, stroke: (top: (paint: rule, thickness: 0.5pt, dash: "dashed")),
        text(muted, output.text.split("\n").map(line => code-line(line, line)).join()),
      )
    }
  })
}
#let chunk(code, output: none) = listing(code, output: output)

// A table that starts with a line of its own is left as it is.
#let ruled(it) = context {
  let (children, columns, ..rest) = it.fields()
  let (header, cells) = (children.filter(c => c.func() == table.header), children.filter(c => c.func() != table.header))
  set text(in-note(8.5pt), number-width: "tabular")
  set par(justify: false, first-line-indent: 0pt)
  show table.cell.where(y: 0): set text(muted, style: "italic") if header != ()
  block(above: 13pt, below: 13pt, table(
    ..rest,
    columns: if columns.all(it => it == auto) { (1fr,) * columns.len() } else { columns },
    inset: (x: 8pt, y: 6pt),
    stroke: (_, y) => if y > 1 { (top: hair(rule)) },
    table.hline(stroke: hair(ink)),
    ..if header != () { (..header, table.hline(stroke: hair(ink))) },
    ..cells,
    table.hline(stroke: hair(ink)),
  ))
}

#let original(lang: none, body) = { set text(lang: lang) if lang != none; text(style: "italic", body) }
#let translation(body) = body
#let parallel(caption: none, ..sides) = block(
  width: 100%, above: 13pt, below: 13pt, inset: (y: 8pt), breakable: false,
  stroke: (top: hair(ink), bottom: hair(rule)),
  context {
    set text(in-note(9pt))
    set par(justify: false, first-line-indent: 0pt)
    if caption != none { block(below: 8pt, text(8pt, muted, emph(caption))) }
    grid(columns: (1fr, 1fr), gutter: 14pt, ..sides)
  },
)
#let dialogue(body) = block(above: 13pt, below: 13pt, {
  set par(spacing: 9pt)
  show terms: it => it.children.map(it => [#text(muted, emph[#it.term.]) #it.description]).join(parbreak())
  plain(body)
})

#let div(class, body) = body
#let web-image(url, alt: "") = prose(alt)
#let tags(..names) = names.pos().join(" · ")

// A margin note is a footnote; without a number, it stays where it is in the text.
#let aside(numbered: true, body) = {
  let body = {
    set figure(placement: none)
    set heading(numbering: none, outlined: false)
    show heading: it => par(text(if numbered { 8pt } else { size }, strong(it.body)))
    body
  }
  if numbered { footnote(body) } else { body }
}

// The changes since a post was published, newest first.
#let history(published, revisions) = {
  let changes = revisions.map(it => if type(it) == dictionary { it } else { (note: it) })
  let all = ((date: published, note: [First published.]),) + changes.sorted(key: it => str(it.at("date", default: "")))
  block(above: 18pt, width: 100%, inset: (top: 8pt), stroke: (top: hair(rule)), breakable: false, {
    set text(8pt, number-width: "tabular")
    set par(first-line-indent: 0pt)
    block(below: 8pt, text(muted, emph[Revisions]))
    grid(
      columns: (1.8em, 6.4em, 1fr), row-gutter: 6pt, column-gutter: 8pt,
      ..all.enumerate(start: 1).rev().map(((i, it)) => ([v#i], it.at("date", default: ""), prose(it.note))).flatten(),
    )
  })
}

// ── The post ────────────────────────────────────────────────────────────────

#let post(
  title: none, description: none, subtitle: none, author: none, date: "", kind: "research note", field: none,
  abstract: none, lead_figure: none, lead_caption: none, revisions: (), ..rest, body,
) = {
  let date = if type(date) == datetime { date.display() } else { date }
  let day = if date != "" { let (year, month, day) = date.split("-").map(int); datetime(year: year, month: month, day: day) }
  let (label, author, details, url) = (
    (label: (field, kind).filter(it => it != none).join(" · "), author: author, details: date, url: "") + site
  )
  let subtitle = if description != none { description } else { subtitle }

  show: numbered
  set document(title: title, author: if type(author) == str and author != "" { author } else { () }, date: day)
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
  show math.equation.where(block: true): it => if it.numbering != none and not it.has("label") {
    uncount(it)
    math.equation(block: true, numbering: none, it.body)
  } else {
    layout(column => {
      let fit = column.width / measure(it).width
      if fit < 1 { set text(size: 1em * fit); it } else { it }
    })
  }
  // as in LaTeX: | is an ordinary symbol, and only \mid is spaced as a relation
  show math.equation: it => { show "|": math.class("normal", sym.bar.v); it }

  show heading: it => context {
    let depth = depth(it.level)
    let (size, above, below) = ((11pt, 17pt, 10pt), (10pt, 15pt, 9pt), (9.5pt, 13pt, 8pt)).at(calc.min(depth, 3) - 1)
    block(above: above, below: below, sticky: true, text(size, weight: 600, hyphenate: false, {
      if it.numbering != none and depth <= 3 { counter(heading).display() + h(1em) }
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

  set figure(placement: auto)
  show figure: it => {
    let number = if it.numbering != none { strong[#it.supplement #it.counter.display(it.numbering).] }
    let caption = if it.caption != none [#number #it.caption.body]
    fig(it.body, caption: caption, framed: it.kind == image, placement: it.placement)
  }
  show figure.where(kind: "env"): environment
  show image: it => if type(it.source) != str { it } else {
    context diagrams.get().at(it.source, default: pic(it))
  }
  show raw.where(block: false): it => text(font: mono, size: 1em * 0.82 / 0.8, it.text)  // it comes at 0.8em
  show raw.where(block: true): it => listing(it)
  show quote.where(block: true): it => quotation(it.body, by: it.attribution)
  show table: it => if it.children.first().func() == table.hline { it } else { ruled(it) }

  {
    show link: external
    // the title and abstract span both columns
    place(top + center, scope: "parent", float: true, clearance: 16pt, {
      set par(justify: false, first-line-indent: 0pt)
      if label != "" { block(below: 11pt, text(9pt, muted, style: "italic", prose(label))) }
      block(below: 11pt, text(20pt, prose(title)))
      if subtitle != none { block(width: 80%, below: 14pt, text(11pt, muted, style: "italic", prose(subtitle))) }
      if author not in (none, "") { block(below: 9pt, text(11pt, prose(author))) }
      if details != "" { block(below: 8pt, text(8.5pt, muted, prose(details))) }
      if url != "" { block(text(8pt, muted, url)) }
      if lead_figure != none {
        block(width: 75%, above: 16pt, fig(lead_figure, caption: [*Figure 1.* #prose(lead_caption)]))
      }
      if abstract != none {
        set text(9pt)
        set par(justify: true, leading: leading(9pt, 1.45))
        block(above: 16pt, below: 8pt, text(weight: 600, tracking: 0.04em, smallcaps[Abstract]))
        block(width: 82%, align(left, prose(abstract)))
      }
      block(above: 16pt, line(length: 100%, stroke: hair(ink)))
    })
    if lead_figure != none { counter(figure.where(kind: image)).update(1) }
    body
    if revisions != () { history(date, revisions) }
  }
  links
}
