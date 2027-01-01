// What a post or page imports:
//
//   #import "/theme/post.typ": *
//   #show: post.with(title: "…", date: "2026-01-01", …)
//
// The same functions are defined twice: web.typ makes HTML for ssg.py to put in the
// site's layout, and pdf.typ a paper, which is also what an editor's preview shows.
// ssg.py's docstring lists them all.

#import (if sys.inputs.at("target", default: "pdf") == "web" { "web.typ" } else { "pdf.typ" }): *
