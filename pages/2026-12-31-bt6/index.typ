#import "/theme/post.typ": *

#show: post.with(
  title: "Lc0 Upgraded",
  date: "2026-12-31",
  kind: "note",
  field: "computer chess",
)

#let softmax = math.op("softmax")
#let pluseq = math.class("relation", "+=")

Recently I was made aware that the folks developing the chess engine #link("https://lczero.org/")[Leela] trained a new main network BT6 (which avoids the mistakes of BT5 and actually gains over BT4), and I'm struck by how much it mirrors Evoformer -- the triplet mechanism is distinctly reminiscent of triangle attention, and so is having separate square (node), pair and edge embeddings.

#figure(image("assets/encoder-block.svg"), caption: [The encoder block])

Each block (above) is a combination of a sigmoid-gated FFN ("SiGLU"?) fed by heavily modified gated MHA, whereby each QK logit is modulated by the pair embeddings (encoding whether this square involves a pin, x-ray, etc) and then a seemingly AdaLN-style scale-shift-gain modulation from the edge stream sandwiching the softmax. The block itself uses pre-norm (finally!) with variable output weighting, which should help control the variance of later layers.

#figure(image("assets/pair-embedding.svg"), caption: [Pair embedding generation])

To generate the edge and pair embeddings, BT6 forms an attack graph of relevant square-square relations in the current position, and generates an embedding for each combination of squares, which are then summed. Notably, the net learns separate embeddings for the forward ("$A$ attacks $B$") and backward ("$B$ is attacked by $A$") since those are, of course, different things. Interestingly, this is where the net now gets its positional information from -- smolgen is not required.

#figure(image("assets/square-embedding.svg"), caption: [Square embedding generation])

The square embeddings are generated more conventionally, though confusingly Lc0 uses seemingly conv-era terminology involving "input planes". In simple terms, each square starts with a 112-dimensional vector of handcrafted features which is then fed through a series of linear layers (with appropriate normalization and modulation) to produce the embedding. Global information comes from feeding the first 12 features (encoding piece occupancy) into a linear layer and then concatenating, further obviating smolgen.

#figure(image("assets/edge-stream-update.svg"), caption: [Updating the edge stream])

The pair stream isn't updated at all (presumably to constantly reinject the attack graph), but the edge stream is updated through its own "transformer" blocks. After reading the logits from each head, the block predicts a gate, 64 logits and a value which are used in a straightforward "attention" computation: for each edge $e_(i j)$ you compute
$
  A_(i j) = softmax("logits") + sigma("gate") \
  e_(i j) pluseq sum_(k in "64 squares") A_(i k) v_(k j) + "the same thing backwards"
$
Unlike Evoformer however, this isn't "true" attention, since the scores are generated individually from each pair instead of from the interactions between pairs.

If I had to guess, the relationship to AlphaFold, even if coincidental, might stem from the latter's formulation of structure prediction as a 3D graph inference problem, which shares some similarity with the attack graphs in chess?
