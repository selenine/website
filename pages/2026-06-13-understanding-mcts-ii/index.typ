#import "/theme/post.typ": *

#show: post.with(
  title: "MCTS From First Principles",
  description: "It's just the chain rule!",
  author: "selena",
  date: "2026-06-13",
  field: "ml",
)

#let vq = $upright(bold(q))$
#let vy = $upright(bold(y))$
#let ve = $upright(bold(e))$
#let vpi = $bold(pi_theta)$
#let vpihat = $bold(hat(pi))$
#let vpibar = $bold(macron(pi))$

Last time, we explored the core idea behind the machine learning algorithm known as Monte Carlo tree search, and noted that the core equation behind it (pUCT) was derived largely by experiment. However, there's since been progress in understanding it theoretically, and this sequel will focus on how one might derive it. #aside[We largely follow the approach in #link("https://arxiv.org/abs/2007.12509")[Grill et al. (2020)], for a deeper view, including generalizations to a broad family of algorithms, please have a read!]

= Setup and Notation

In a slight change from last time (to something that's more in line with mainstream reinforcement learning literature), denote each state (such as a board position) by $x$, each action (such as a move) by $a$, and the policy value (or just policy) of $a$ at $x$ by $pi_theta (a|x)$, where $theta$ parameterizes the policy. #aside[For example, if $pi$ was a neural network then $theta$ lists its weights and biases]. Also, we'll note that policies are always expressed as probability distributions (simply by defining each state's value as a proportion of the total), which will allow for some nice tricks later on. Now, let's define $hat(pi)$ to be the _empirical visit distribution_, or the normalized visit counts for each action from a given state #aside[The use of the policy-style notation $hat(pi)$ is intentional; this will turn out to be the target we're optimizing our policy towards]
$
  hat(pi)(a|x) = (1 + n(x, a)) / (abs(cal(A)) + sum_b n(x, b))
$
You'll note that we've added $+1$ to the numerator, this will prevent a division by zero later on #aside[It also disappears in the final result, so it doesn't matter that we've done this] Moving forward, we'll use the shorthand $n_a$ for $n(x, a)$ when $x$ is obvious, and $N(x)$ for the sum $sum_b n_b$ (or the number of actions taken at all). Additionally, define the special constant $lambda_N$ by
$
  lambda_N = c dot.op sqrt(sum_b n_b) / (abs(cal(A)) + sum_b n_b)
$

Now recall that the pUCT formula (from last time) chose the action $a^star.op$ that maximized
$
  a^star.op = arg max_a [Q(x, a) + c_"pUCT" dot.op pi_theta (a|x) dot.op sqrt(sum_b n_b) / (1 + n_a)]
$
If we set $c = c_"pUCT"$, our two newly defined quantities allow us re-express $a^star.op$ as
$
  a^star.op = arg max_a [Q(x, a) + lambda_N dot.op (pi_theta (a|x)) / (hat(pi)(a|x))]
$
Using boldface notation to form vectors over all actions (so for example $vq$ is the vector of $Q(x, a)$s) we can compactly write
$
  a^star.op = arg max [vq + lambda_N vpi / vpihat]
$
This shorthand will save us a lot of notational hassle moving forward.

Lastly, one useful quantity that will keep showing up is the _Kullback-Leibler divergence_ between two distributions, which is defined as
$
  "KL"[p, q] = sum_x (p(x) log p(x) - p(x) log q(x))
$
or the average difference between the log-probabilities of $P$ and $Q$ _with respect to_ $P$. More compactly (and standardly), we may write
$
  "KL"[p, q] = sum_x p(x) log(p(x) / q(x))
$

= Deriving the Update Rule

Suppose we're given a "prior" policy $vpi$ and a vector $vq$ of estimated values. Ideally, we'd like to base our actions on $vq$ directly, since, unlike the policy, they're updated live from the search. However, $vq$ is obtained from perhaps a few thousand positions, while $vpi$ is fitted across millions of games. We can compromise by finding the best policy with respect to $vq$ using $vpi$ as a reference point, formally:
$
  vpibar = arg max_(vy in Delta) [vq^top vy - lambda"KL"[vpi, vy]]
$
where $Delta$ is the set of probability distributions (and hence policies) over $cal(A)$. The KL-divergence penalizes $vy$ from straying too far from $vpi$, and $lambda$ controls its strength. #aside[This is why it's useful to express policies as distributions! Otherwise we couldn't use the KL-divergence]

MCTS, on the other hand, only increments the visit count $n_a$ of the action $a$ it chooses, so a natural question is finding the _best_ increment possible. If we write the objective as
$
  f(vy) = vq^top vy - lambda"KL"[vpi, vy]
$
we'd then like to solve
$
  arg max_a (partial f(vpihat)) / (partial n_a)
$
where we've frozen $vq$ and $lambda$ to indicate that we're finding the right $a$ with respect _where we are right now_. Also, we're incrementing this objective with respect to the _visit distribution_ $vpihat$, since that's what pUCT actually changes. #aside[You might have noticed that this implies $n_a$ is continuous, but the point of this step is to merely choose the direction in which to update. As you'll see, this is the direction in which the discrete version updates too!]

Since $f$ depends on $n_a$ only through $vpihat$, the computation itself is a simple application of the multivariate chain rule. First, note that in
$
  partial / (partial n_a) ((1 + n_b) / (abs(cal(A)) + sum_c n_c))
$
the numerator changes only when $b = a$, while the denominator changes every time (since $c$ equals $a$ _somewhere_). Writing $delta_(a b)$ for the "increment function" #aside[Better known as the _Kronecker delta_] that equals $1$ if $b = a$ and $0$ if not, we get that
$
  (partial hat(pi)(b)) / (partial n_a) = (delta_(a b) (abs(cal(A)) + N) - (n_b + 1)) / ((abs(cal(A)) + N)^2) = (delta_(a b) - hat(pi)(b)) / (abs(cal(A)) + N)
$
which, after collecting over all $b$, gives
$
  (partial vpihat) / (partial n_a) = (ve_a - vpihat) / (abs(cal(A)) + N)
$
where $ve_a$ is the distribution #aside[Or alternatively, basis vector in $RR^(cal(A))$] that is $1$ at $a$ and $0$ everywhere else. This is simply the formal version of the intuitive statement that picking action $a$ nudges the visit distribution towards it.

We are left with how $f$ changes with respect to $vpihat$ Expanding the KL-divergence yields
$
  f(vy) = vq^top vy + lambda sum_b pi_theta (b) log y_b - lambda sum_b pi_theta (b) log pi_theta (b)
$
Since our policy is fixed as we search, the last term is independent of $vy$, so the derivatives with respect to each $y_b$ are simply
$
  nabla f(vy) = vq + lambda vpi / vy
$
where we again divide term-by-term.

Putting the two together, we get
$
  (partial f(vpihat)) / (partial n_a) = nabla f(vpihat)^top (partial vpihat) / (partial n_a) = 1 / (abs(cal(A)) + N) (vq + lambda vpi / vpihat)^top (ve_a - vpihat)
$
Taking the dot product with $ve_a$ gives the $a$-th entry of $vq$, and doing the same with $vpihat$ gives $vq^top vpihat + lambda sum_b pi_theta (b) = vq^top vpihat + lambda$, since policies are always probability distributions. Therefore, we have the solution
$
  (partial f(vpihat)) / (partial n_a) = 1 / (abs(cal(A)) + N) [(q_a + lambda (pi_theta (a)) / (hat(pi)(a))) - (vq^top vpihat + lambda)]
$

We're left with interpreting what the maximizing action _actually does_. First, observe that the second bracket depends on the visit counts but _is the same for every action_, so we can subtract it without changing the optimal action. Likewise, the multiplier $1 / (abs(cal(A)) + N)$ is also the same for every action while also being positive, so we may also drop it without changing the result. This gives
$
  arg max_a (partial f(vpihat)) / (partial n_a) = arg max_a [q_a + lambda (pi_theta (a)) / (hat(pi)(a))]
$
Making the final assignment $lambda = lambda_N$ then recovers pUCT as promised. Or intuitively, pUCT _picks the exact action that best optimizes the visit distribution_.

== Why use steepest ascent over discrete steps?

Take a peek at what incrementing $n_a$ actually does:
$
  vpihat_"new" = (1 - gamma) thin vpihat + gamma thin ve_a, wide gamma = 1 / (abs(cal(A)) + N + 1)
$
This means that $vpihat_"new" - vpihat = gamma(ve_a - vpihat)$, and the discrete step in fact goes in the same direction as the derivative!

== MCTS-as-Sampling

You may be wondering why we have to stick with $vpihat$ at all, when we might instead directly pursue the optimal solution $vpibar$. This is a great question, and as it turns out, $vpibar$ can be computed in closed form! Specifically, it is given by
$
  vpibar = (lambda bold(pi)_theta) / (alpha - vq)
$
where $alpha$ is a normalizing constant found via binary search.

#details[Proof][
We need to show two things: that a unique $alpha$ exists, and that the resulting $vpibar$ is in fact optimal. The first statement is obviously true, since the function
$
  h(alpha) = sum_a (lambda pi_theta (a)) / (alpha - q_a)
$
is continuously decreasing from $+oo$ to $0$ on $(max_b q_b, oo)$ and so must equal $1$ _somewhere_. For the second statement, write
$
  f(vy) = sum_a q_a y_a + lambda sum_a pi_theta (a) log y_a + "const"
$
and rearrange the given statement to get $lambda pi_theta (a) slash macron(pi)(a) = alpha - q_a$, so that
$
  f(vy) - f(vpibar) = sum_a q_a (y_a - macron(pi)(a)) + lambda sum_a pi_theta (a) log y_a / (macron(pi)(a))
$
Using $log x <= x - 1$, we may write
$
  f(vy) - f(vpibar) &<= sum_a q_a (y_a - macron(pi)(a)) + lambda sum_a pi_theta (a) (y_a / (macron(pi)(a)) - 1) \
  &= sum_a q_a (y_a - macron(pi)(a)) + sum_a (alpha - q_a) (y_a - macron(pi)(a)) \
  &= alpha(sum_a y_a - sum_a macron(pi)(a)) = alpha(1 - 1) = 0
$
Or put simply, $f(vy) - f(vpibar) <= 0$ with equality only where $y_a slash macron(pi)(a) = 1$ for all $a$, or alternatively, the optimum is attained only when $vy = vpibar$ as required.
]

But this means we can improve on pUCT simply by sampling from $vpibar$ instead of $vpihat$, as Grill et al. (2020) do, so our theory was worth it after all.

= What's Next: Extensions to MCTS

Having covered the core of how Monte Carlo tree search works, I'd next like to explore how it's been extended and improved over the years. Specifically, I plan to cover how we can use the MCTS-as-sampling idea to efficiently parallelize it across GPUs. See you then!
