#import "/theme/post.typ": *

#show: post.with(
  title: "Maximum-Likelihood RL",
  date: "2026-12-27",
  kind: "note",
  field: "ml",
)

The paper #link("https://arxiv.org/abs/2602.02710")[Tajwar et al. (2026)], proposes an interesting connection between RL and ordinary MLE: if you have a task with binary reward, you can write
$
  J_"RL" = EE_(x tilde rho, z tilde pi_theta (dot.op|x)) [R(x, z)] = EE_(x tilde rho) [p_theta^"pass" (x)]
$
But this is just MLE with the logarithm around $p_theta^"pass" (x)$ removed, and we can express the latter without the logarithm as
$
  J_"ML" &= EE_(x tilde rho) [log p_theta^"pass" (x)] \
  &= EE_(x tilde rho) [-sum_(k = 1)^oo ((1 - p_theta^"pass" (x))^k) / k]
$
whose gradient is
$
  nabla_theta J_"ML" &= EE_(x tilde rho) [sum_(k = 1)^oo 1 / k nabla_theta"pass@"k(x)] \
  &= EE_(x tilde rho) [underbrace(nabla_theta"pass@1"(x), nabla_theta J_"RL") + "higher order terms"]
$
Remarkably, estimating this gradient merely requires a one-line change: instead averaging the weighted score-function $r log pi_theta (z, x)$ over all samples, you only average over the succesful samples! In essence, you're performing SFT on your own successes as you go, and yet the method seems to not suffer from any of the memorization-relation pathologies of ordinary SFT\... how?
