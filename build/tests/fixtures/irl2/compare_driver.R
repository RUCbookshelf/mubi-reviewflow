#!/usr/bin/env Rscript
# Independent A4 comparison driver for one exported ReviewFlow reproduction bundle.
#
# Usage:
#   Rscript --vanilla compare_driver.R <bundle_dir> <output_json>
#
# This script does not import product code. It reads only the files in the
# exported bundle and recomputes the pooled model on three independent paths:
#
#   a. from analysis_input.csv yi/vi: metafor rma() and hand-written formulas
#      (fixed inverse-variance Q, I-squared, tau-squared, weights, normal and
#      HKSJ intervals, t(k-2) prediction interval);
#   b. from source_inputs.csv raw fields: rebuild yi/vi with escalc() or the
#      hand-written approximate-J formula, then compare with analysis_input.csv;
#   c. from specification.json: read the declared critical-value branch and show
#      how far the 1.96 branch is from the exact qnorm branch on this sample, so
#      a wrong branch cannot hide inside the tolerance.
#
# Output: JSON with per-item values, differences against the bundle's own
# r_results.csv, the branch check, and the R/metafor versions.

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 2) {
  stop("usage: compare_driver.R <bundle_dir> <output_json>")
}
bundle_dir <- normalizePath(args[[1]], mustWork = TRUE)
output_json <- args[[2]]

locale_candidates <- c("en_US.UTF-8", "English_United States.utf8", "C.UTF-8", "UTF-8")
for (candidate in locale_candidates) {
  attempt <- tryCatch(Sys.setlocale("LC_CTYPE", candidate), error = function(e) "")
  if (!is.na(attempt) && nzchar(attempt) && attempt != "C") break
}

if (!requireNamespace("metafor", quietly = TRUE)) stop("metafor is required")
if (!requireNamespace("jsonlite", quietly = TRUE)) stop("jsonlite is required")

read_char_table <- function(path) {
  if (requireNamespace("readr", quietly = TRUE)) {
    return(as.data.frame(readr::read_csv(path, col_types = readr::cols(.default = "c"),
                                         na = character(), progress = FALSE)))
  }
  utils::read.csv(path, colClasses = "character", fileEncoding = "UTF-8-BOM",
                  check.names = FALSE, na.strings = character())
}

num <- function(value) suppressWarnings(as.numeric(value))
pretty <- function(value) if (is.null(value) || length(value) != 1 || is.na(value) ||
  !is.finite(value)) NA else as.numeric(value)

input_path <- file.path(bundle_dir, "analysis_input.csv")
source_path <- file.path(bundle_dir, "source_inputs.csv")
spec_path <- file.path(bundle_dir, "specification.json")
results_path <- file.path(bundle_dir, "r_results.csv")

dat <- read_char_table(input_path)
spec <- jsonlite::fromJSON(spec_path, simplifyVector = FALSE)
yi <- num(dat$yi)
vi <- num(dat$vi)
k <- length(yi)
df <- k - 1

model <- spec$design$model
ci_method <- spec$design$ci_method
measure <- spec$design$measure

method_code <- switch(model, fixed = "FE", random = "DL", random_pm = "PM",
                      random_reml = "REML", stop("unknown model"))
fit <- metafor::rma.uni(yi = yi, vi = vi, method = method_code,
                        control = if (model == "random_reml")
                          list(threshold = 1e-12, maxiter = 1000) else list())

# (a) independent recomputation from yi/vi.
w_fixed <- 1 / vi
fixed_effect <- sum(w_fixed * yi) / sum(w_fixed)
q_value <- sum(w_fixed * (yi - fixed_effect)^2)
i2 <- if (q_value > 0) max(0, (q_value - df) / q_value) * 100 else 0
tau2 <- if (model == "fixed") 0 else as.numeric(fit$tau2)
if (model == "random") {
  # DerSimonian-Laird through the pairwise identity, deliberately a different
  # algebraic route from the bundle script: with W = sum(w),
  #   Q = (1/W) * sum_{i<j} w_i w_j (y_i - y_j)^2
  #   c = (2/W) * sum_{i<j} w_i w_j
  #   tau2 = (Q - df) / c = (sum_{i<j} w_i w_j (y_i - y_j)^2 - df * W) / (2 * sum_{i<j} w_i w_j)
  # Neither W - sum(w^2) / W nor metafor's projection-matrix trace is formed, so
  # no subtraction of nearly equal numbers happens when one weight dominates.
  pair <- which(upper.tri(diag(k)), arr.ind = TRUE)
  pair_weight <- w_fixed[pair[, 1]] * w_fixed[pair[, 2]]
  pair_total <- sum(pair_weight)
  pair_gap <- (yi[pair[, 1]] - yi[pair[, 2]])^2
  tau2 <- if (pair_total > 0)
    max(0, (sum(pair_weight * pair_gap) - df * sum(w_fixed)) / (2 * pair_total)) else 0
}
if (model == "random_pm") {
  eq <- function(t2) {
    w <- 1 / (vi + t2)
    mu <- sum(w * yi) / sum(w)
    sum(w * (yi - mu)^2) - df
  }
  if (q_value - df <= 0) {
    tau2 <- 0
  } else {
    hi <- max(1e-8, max(vi), as.numeric(fit$tau2))
    guard <- 0
    while (eq(hi) > 0 && guard < 200) { hi <- hi * 2; guard <- guard + 1 }
    tau2 <- stats::uniroot(eq, c(0, hi), tol = 1e-12)$root
  }
}
w <- if (model == "fixed") w_fixed else 1 / (vi + tau2)
pooled <- sum(w * yi) / sum(w)
se <- sqrt(1 / sum(w))
critical <- if (ci_method == "hksj") stats::qt(0.975, df) else if (model == "random_reml")
  stats::qnorm(0.975) else 1.96
se_used <- se
if (ci_method == "hksj") {
  s2 <- sum(w * (yi - pooled)^2) / df
  se_used <- se * sqrt(max(1, s2))
}
ci_low <- pooled - critical * se_used
ci_high <- pooled + critical * se_used
pi_low <- NA_real_; pi_high <- NA_real_
if (model != "fixed" && k >= 3) {
  spread <- stats::qt(0.975, k - 2) * sqrt(tau2 + se_used^2)
  pi_low <- pooled - spread; pi_high <- pooled + spread
}

# HKSJ cross-check with metafor's adhoc test.
adhoc <- NULL
if (ci_method == "hksj") {
  adhoc <- tryCatch(metafor::rma.uni(yi = yi, vi = vi, method = method_code,
                                     test = "adhoc"), error = function(e) NULL)
}

# (b) independent rebuild from source_inputs.csv.
source <- read_char_table(source_path)
rebuild_mismatches <- list()
if (nrow(source) == nrow(dat)) {
  for (index in seq_len(nrow(source))) {
    row <- source[index, , drop = FALSE]
    status <- row$input_status
    rebuilt_yi <- NA_real_; rebuilt_vi <- NA_real_
    if (identical(status, "arm_counts_present") && measure %in% c("OR", "RR")) {
      a <- num(row$events_t); n1 <- num(row$total_t)
      c1 <- num(row$events_c); n2 <- num(row$total_c)
      add <- if (identical(row$correction, "0.5")) 0.5 else 0
      es <- metafor::escalc(measure = measure, ai = a, bi = n1 - a, ci = c1, di = n2 - c1,
                            add = add, to = if (add > 0) "only0" else "none",
                            data = data.frame(ai = a, bi = n1 - a, ci = c1, di = n2 - c1))
      rebuilt_yi <- as.numeric(es$yi); rebuilt_vi <- as.numeric(es$vi)
    } else if (identical(status, "summary_arms_present")) {
      n1 <- num(row$n_t); m1 <- num(row$mean_t); s1 <- num(row$sd_t)
      n2 <- num(row$n_c); m2 <- num(row$mean_c); s2 <- num(row$sd_c)
      if (measure == "MD") {
        es <- metafor::escalc(measure = "MD", m1i = m1, sd1i = s1, n1i = n1,
                              m2i = m2, sd2i = s2, n2i = n2,
                              data = data.frame(m1i = m1, sd1i = s1, n1i = n1,
                                                m2i = m2, sd2i = s2, n2i = n2))
        rebuilt_yi <- as.numeric(es$yi); rebuilt_vi <- as.numeric(es$vi)
      } else if (measure == "SMD") {
        if (identical(row$bias_correction, "exact_gamma_ratio") &&
            identical(row$variance_method, "metafor_vtype_LS2")) {
          es <- metafor::escalc(measure = "SMD", m1i = m1, sd1i = s1, n1i = n1,
                                m2i = m2, sd2i = s2, n2i = n2, vtype = "LS2",
                                data = data.frame(m1i = m1, sd1i = s1, n1i = n1,
                                                  m2i = m2, sd2i = s2, n2i = n2))
          rebuilt_yi <- as.numeric(es$yi); rebuilt_vi <- as.numeric(es$vi)
        } else if (identical(row$bias_correction,
                             "approximate_1_minus_3_over_4df_minus_1")) {
          total <- n1 + n2; dfi <- total - 2
          pooled_sd <- sqrt(((n1 - 1) * s1^2 + (n2 - 1) * s2^2) / dfi)
          j <- 1 - 3 / (4 * dfi - 1)
          d <- (m1 - m2) / pooled_sd
          rebuilt_yi <- j * d
          rebuilt_vi <- j^2 * (total / (n1 * n2) + d^2 / (2 * total))
        }
      }
    }
    if (is.finite(rebuilt_yi)) {
      abs_yi <- abs(rebuilt_yi - yi[index])
      abs_vi <- abs(rebuilt_vi - vi[index])
      if (abs_yi > 1e-9 || abs_vi > 1e-9) {
        rebuild_mismatches[[length(rebuild_mismatches) + 1]] <- list(
          result_id = source$result_id[index], abs_yi = abs_yi, abs_vi = abs_vi)
      }
    }
  }
}

# (c) critical-value branch check.
branch <- spec$method$ci_rule
normal_196 <- if (model == "fixed") 1.96 else 1.96
normal_exact <- stats::qnorm(0.975)
branch_gap <- abs(normal_196 - normal_exact)
branch_check <- list(
  declared = branch,
  uses_196 = model != "random_reml" && ci_method == "normal",
  normal_196 = normal_196,
  normal_exact = normal_exact,
  gap = branch_gap,
  distinguishable = branch_gap * abs(se_used) > 1e-9
)

# Compare with the bundle's own r_results.csv (ReviewFlow-side computation).
own <- if (file.exists(results_path)) read_char_table(results_path) else NULL
own_value <- function(item) {
  if (is.null(own)) return(NA_real_)
  row <- own[own$item == item, , drop = FALSE]
  if (nrow(row) == 0) return(NA_real_)
  pretty(num(row$value_analysis[[1]]))
}
items <- list(
  pooled = pooled, ci_low = ci_low, ci_high = ci_high, se = se_used,
  tau2 = if (model == "fixed") NA_real_ else tau2, q = q_value,
  q_df = df, i2_percent = i2, pi_low = pi_low, pi_high = pi_high
)
diff_rows <- lapply(names(items), function(item) {
  expected <- own_value(item)
  value <- pretty(items[[item]])
  if (is.na(expected) || is.na(value)) {
    list(item = item, own = expected, independent = value, abs_diff = NA, rel_diff = NA)
  } else {
    abs_diff <- abs(value - expected)
    list(item = item, own = expected, independent = value, abs_diff = abs_diff,
         rel_diff = if (expected == 0) abs_diff else abs_diff / abs(expected))
  }
})
names(diff_rows) <- names(items)

payload <- list(
  schema = "reviewflow.reproduction.independent_check/1",
  bundle_dir_basename = basename(bundle_dir),
  measure = measure,
  model = model,
  ci_method = ci_method,
  k = k,
  r_version = R.version.string,
  metafor_version = as.character(utils::packageVersion("metafor")),
  locale = Sys.getlocale("LC_CTYPE"),
  independent_values = items,
  own_r_results = diff_rows,
  rebuild_mismatches = rebuild_mismatches,
  branch_check = branch_check,
  metafor = list(
    pooled = as.numeric(fit$b),
    se = as.numeric(fit$se),
    ci_low = as.numeric(fit$ci.lb),
    ci_high = as.numeric(fit$ci.ub),
    tau2 = if (is.null(fit$tau2)) NA_real_ else as.numeric(fit$tau2),
    q = as.numeric(fit$QE),
    i2 = as.numeric(fit$I2),
    hksj_se = if (is.null(adhoc)) NA_real_ else as.numeric(adhoc$se),
    hksj_ci_low = if (is.null(adhoc)) NA_real_ else as.numeric(adhoc$ci.lb),
    hksj_ci_high = if (is.null(adhoc)) NA_real_ else as.numeric(adhoc$ci.ub)
  )
)
jsonlite::write_json(payload, output_json, auto_unbox = TRUE, digits = 17,
                     pretty = TRUE, null = "null")
cat("independent check written to", output_json, "\n")
