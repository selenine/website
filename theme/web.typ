// A post as HTML. ssg.py does the rest: it numbers and places the margin notes, puts
// in the diagrams, highlights the code, and sets the page around it all.

#import "common.typ": *

#let tag(name, class: none, ..attrs, body) = html.elem(
  name,
  attrs: (if class != none { (class: class) } else { (:) }) + attrs.named(),
  body,
)
#let paragraphs(body) = {
  body
  parbreak()
}  // so that even one line is a <p>
#let cite-line(by) = if by != none { tag("p", class: "attribution")[— #by] }

// ── The post ────────────────────────────────────────────────────────────────

#let rules(body) = {
  show: numbered
  show heading: it => context {
    let depth = depth(it.level)
    let references = it.body == [References]
    tag("h" + str(it.level), class: "sec-" + str(depth) + if references { " references" }, {
      if depth <= 3 and it.numbering != none { tag("span", class: "secnum", counter(heading).display()) }
      it.body
    })
  }
  show math.equation.where(block: true): it => {
    uncount(it)
    tag("div", class: "equation", {
      it
      if it.has("label") { tag("div", class: "equation-number", counter(math.equation).display()) }
    })
  }
  // not in Typst's HTML yet
  show math.overline: it => tag("mrow", class: "overline", it.body)
  show math.underline: it => tag("mrow", class: "underline", it.body)
  show math.cancel: it => tag(
    "mrow",
    class: if it.cross { "cancel cross" } else if it.inverted { "cancel inverted" } else { "cancel" },
    it.body,
  )
  show image: it => tag("img", src: it.source, alt: if it.alt != none { it.alt } else { "" }, none)
  show figure: it => tag("figure", {
    if it.kind == image { tag("div", class: "fig-media", it.body) } else { it.body }
    if it.caption != none {
      let number = if it.numbering != none [#it.supplement #it.counter.display(it.numbering).]
      tag("figcaption", {
        tag("b", number)
        [ ]
        it.caption.body
      })
    }
  })
  show figure.where(kind: "env"): it => tag(
    "div",
    class: env-class(it),
    paragraphs({
      tag("span", class: "env-label", env-name(it))
      [ ]
      it.body
    }),
  )
  show table.cell: it => if it.align == auto { it } else { tag("site-cell", data-align: repr(it.align.x), it) }
  show quote.where(block: true): it => tag("blockquote", {
    paragraphs(it.body)
    cite-line(it.attribution)
  })
  show raw.where(block: true): it => tag("pre", data-lang: if it.lang != none { it.lang } else { "" }, it.text)
  body
}

// Front matter with markup in it goes alongside as HTML, its place held by its path.
#let plain(value, path) = {
  if type(value) == content { (html: path) } else if type(value) == datetime { value.display() } else if (
    type(value) == dictionary
  ) { value.pairs().map(((k, v)) => (k, plain(v, path + "." + k))).to-dict() } else if type(value) == array {
    value.enumerate().map(((i, v)) => plain(v, path + "." + str(i)))
  } else { value }
}
#let marked-up(value, path) = {
  if type(value) == content { ((path, value),) } else if type(value) == dictionary {
    value.pairs().map(((k, v)) => marked-up(v, path + "." + k)).sum(default: ())
  } else if type(value) == array {
    value.enumerate().map(((i, v)) => marked-up(v, path + "." + str(i))).sum(default: ())
  } else { () }
}
#let part(name, body) = tag("site-part", data-name: name, body)

#let post(..meta, body) = {
  show: rules
  let meta = meta.named()
  part("meta", raw(json.encode(plain(meta, "meta"), pretty: false)))
  for (path, value) in marked-up(meta, "meta") { part(path, value) }
  if meta.at("lead_figure", default: none) != none and meta.at("kind", default: none) != "note" {
    counter(figure.where(kind: image)).update(1)
  }
  part("body", body)
}

// ── What can go in one ──────────────────────────────────────────────────────

#let aside(numbered: true, body) = {
  set heading(numbering: none, outlined: false)
  show heading: it => tag("p", class: "aside-heading", strong(it.body))
  tag("span", class: "aside-note", data-numbered: repr(numbered), body)
}

#let collapsible(class, inner, default, args) = {
  let (summary, body) = titled(args, default)
  tag(
    "details",
    ..if class != none { (class: class) },
    {
      tag("summary", summary)
      tag("div", class: inner, paragraphs(body))
    },
  )
}
#let details(..args) = collapsible(none, "details-body", [Details], args)
#let step(..args) = collapsible("step", "step-body", [Step], args)

#let epigraph(attribution: none, body) = tag("div", class: "epigraph", {
  paragraphs(body)
  cite-line(attribution)
})

#let original(lang: none, body) = tag("div", class: "original", ..if lang != none { (lang: lang) }, paragraphs(body))
#let translation(body) = tag("div", class: "translation", paragraphs(body))
#let parallel(caption: none, ..sides) = tag("div", class: "parallel", {
  if caption != none { tag("p", class: "parallel-caption", caption) }
  sides.pos().join()
})

#let dialogue(body) = {
  show terms.item: it => tag("p", {
    tag("span", class: "speaker")[#it.term.]
    [ ]
    it.description
  })
  show terms: it => it.children.join()
  tag("div", class: "dialogue", body)
}

#let div(class, body) = tag("div", class: class, paragraphs(body))
#let chunk(code, output: none) = tag("site-chunk", {
  code
  output
})
#let gloss(term, ..shown) = tag("a", class: "gloss", data-term: term, shown.pos().at(0, default: term))
#let divider = tag("hr", none)
#let web-image(url, alt: "") = tag("img", src: url, alt: alt, none)
#let tags(..names) = tag("div", class: "tag-list", style: "margin: 1.5rem 0 2rem;", {
  names.pos().map(name => tag("span", class: "tag", name)).join()
})
