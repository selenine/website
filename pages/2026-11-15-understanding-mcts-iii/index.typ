#import "/theme/post.typ": *

#show: post.with(
  title: "Parallelizing MCTS with Particles",
  description: "Making tree-search embarrassingly parallel (almost)",
  author: "selena",
  date: "2026-11-15",
  field: "ml",
)

#let vpihat = $bold(hat(pi))$
#let vpibar = $bold(macron(pi))$
#let softmax = math.op("softmax")
#let ESS = math.op("ESS")

We've so far covered the intuition and formalism behind Monte Carlo tree search, a search algorithm that's proven highly efficient in computer game playing. This time, we'll go through parallelizing MCTS through the use of particles (largely via #link("https://arxiv.org/abs/2605.08982")[Oren et al. (2026)]), which you can think of as independent little "threads" each searching the tree. Despite MCTS ostensibly being a sequential algorithm, we will show that any given thread does not depend on any of the others!

= Particle Monte Carlo Tree Search

You may recall that we recast MCTS as sampling in the last blogpost by using the optimal solution $vpibar$ instead of the empirical visit distribution $vpihat$. This begs the question: since pUCT was the only sequential step in MCTS, couldn't we just sample arbitrarily many times (say, $N$ times) from $vpibar$, and independently evaluate the network for each sample? In fact, we can! This is the basis of _simple PMCTS_, where, at each iteration $i$, you simply sample and then evaluate $N$ independent "particles" in batch-parallel, and backpropagate all the observed returns.

== A Ghost in the Math

Let's try and justify our intutions by formalizing the backpropagation rule. Let $nu_i^n (s_t)$ be the observed return at iteration $i$ of the $n$th particle at the $t$th state through its trajectory. #aside[We're using superscripted variables, so this is _not_ raising $nu_i (s_t)$ to the $n$th power!] If these returns are independently and identically distributed#aside[And therefore uncorrelated] with mean $V^(pi_i) (s_t)$ and variance $sigma_i (s_t)$, then the mean particle return $nu_i (s_t)$ also has mean $V^(pi_i) (s_t)$ with reduced variance $sigma_i (s_t) slash N_i (s_t)$, where we're dividing by the total visits through $s_t$ at iteration $i$ by _all_ particles. The new node value $v_(i + 1) (s_t)$ is then
$
  v_(i + 1) (s_t) &= (M_i (s_t) v_i (s_t) + N_i (s_t) nu_i (s_t)) / (M_i (s_t) + N_i (s_t)) \
  &= v_i (s_t) + ((nu_i (s_t) - v_i (s_t)) N_i (s_t)) / (M_(i + 1) (s_t))
$
where $M_i (s_t)$ is the cumulative visits through $s_t$ for _all_ iterations up to $i$. Seems like we've justified our intuitions right?

The thing is, two particles could follow the exact same trajectory through the search tree, in which case their returns are _fully_ correlated#aside[Assuming deterministic neural network evaluation, as is standard practice], and our update rule is broken! Specifically, the extra particles add extra weight to each node without adding extra information, breaking our assumptions.

== Weighted PMCTS: A Fix

There are two fixes: we need to first prevent identical trajectories by "flattening" the distribution from which actions are sampled (that is, the policy), and delete the duplicates that remain#aside[For instance, by masking out all but one of the duplicated returns]. For the former, we can parameterize the policy as $pi(a_t|s_t) = softmax("logits"_t)$#aside[Which is defined as $
  softmax(x) = exp(x_i) / (sum_i exp(x_i))
$], in which case flattening corresponds to dividing all the logits by some constant $eta > 1$#aside[Some viewers may recognize $eta$ as the _softmax temperature_]. However, this ties the node statistics to a weaker policy #aside[Since the probability of good actions is lessened in favor of bad ones], so we can reweight them using the _sequential importance ratio_
$
  w_t^n = product_(tau <= t) (macron(pi)_i (a^n_tau|s^n_tau)) / (tilde(pi)_i (a^n_tau|s^n_tau)) = w_(t - 1) (macron(pi)_i (a^n_t|s^n_t)) / (tilde(pi)_i (a^n_t|s^n_t)), wide tilde(pi)_i (a^n_t|s^n_t) prop macron(pi)_i (a^n_t|s^n_t)^(1 / eta)
$
The backpropagation then uses the average of all observed returns $nu_i^n (s_t)$ weighted by $w_t^n$, where we've made sure to delete duplicates. To update to $v_i (s_t)$ itself, we may use the _effective sample size estimator_ $VV (nu_i (s_t) approx sum_n (w_T^n (s_t))^2$, and update via
$
  v_(i + 1) (s_t) = v_i (s_t) + ((nu_i (s_t) - v_i (s_t)) ESS_i (s_t)) / (M_(i + 1) (s_t))
$
where $M_(i + 1) (s_t)$ is now the cumulative effective sample size

== Retrospective Reweighting

We can go a step further and fix another problem general to all MCTS: overcommitment to catastrophic returns. Say you have some state $s_t$ where most actions are favorable except one, say $tilde(a)_t$. If the node following $tilde(a)_t$ is expanded, a sharp negative return is generated, which then contaminates the entire trajectory even if this action is entirely unlikely to be taken in practice. To fix this, we may pre-emptively compute the policy for the _next_ iteration $macron(pi)_(i + 1) (a^n_t|s^n_t)$ using the formula from #link("https://arxiv.org/abs/2007.12509")[Grill et al. (2020)], and use _that_ in the importance ratio, so that
$
  w_t^n = w_(t - 1) (macron(pi)_(i + 1) (a^n_t|s^n_t)) / (tilde(pi)_i (a^n_t|s^n_t))
$
That's it!

= Conclusion

At this point, I've pretty much exhausted all that I'd like to say about MCTS, and will probably move to other topics. I hope you enjoyed!
