// Numbering and cross-references, the same on the web and in the PDFs.

// Headings are numbered from the highest level used, three levels deep.
#let depth(level) = {
  let top = calc.min(..query(heading.where(outlined: true)).map(it => it.level), 6)
  calc.max(1, level - top + 1)
}
#let section-number(..n) = {
  let n = n.pos()
  let skipped = n.len() - depth(n.len())
  if n.len() - skipped <= 3 { numbering("1.1", ..n.slice(skipped)) }
}

// "Theorem 2", "Figure 3", "§2.1" or "(1)"
#let reference(it) = {
  let to = it.element
  if to == none or it.supplement != auto { return it }
  if to.func() == heading {
    link(it.target, [§#numbering(section-number, ..counter(heading).at(to.location()))])
  } else if to.func() == math.equation {
    link(it.target, numbering("(1)", ..counter(math.equation).at(to.location())))
  } else if to.func() == figure and to.numbering == none {
    link(it.target, to.supplement)
  } else { it }
}

#let numbered(body) = {
  set heading(numbering: section-number)
  show heading.where(body: [References]): set heading(numbering: none)
  set math.equation(numbering: "(1)")
  show ref: reference
  body
}

// Only an equation with a label gets a number.
#let uncount(it) = if not it.has("label") and it.numbering != none { counter(math.equation).update(n => n - 1) }

// A theorem or proof is a figure, so that it can be labelled and counted (all kinds
// together): its name is the supplement, a note as in "Lemma 2 (Pinsker)" the caption,
// and its class a tag at the start of the body.
#let env(class, default, number, name: none, note: none, body) = figure(
  kind: "env",
  supplement: if name == none { default } else { name },
  numbering: number,
  placement: none,
  caption: note,
  [#metadata(class)#body],
)
#let env-class(it) = it.body.children.first().value
#let env-name(it) = {
  it.supplement
  if it.numbering != none [ #it.counter.display(it.numbering)]
  if it.caption != none [ (#it.caption.body)]
  [.]
}
#let thm = env.with("thm", "Theorem", "1")
#let dfn = env.with("dfn", "Definition", "1")
#let rmk = env.with("rmk", "Remark", "1")
#let pf = env.with("pf", "Proof", none)

// (summary, body) from #details[body] or #details[Summary][body]
#let titled(args, default) = {
  let args = args.pos()
  (if args.len() > 1 { args.first() } else { default }, args.last())
}
