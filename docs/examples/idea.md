# Idea Summary

## Problem Statement

Does L2 weight decay reduce held-out error of an SGD-trained linear model when training data are scarce and features are correlated? (synthetic demonstration)

Demonstrates the ResearchOrchestra workflow end to end on a CPU-only synthetic task.

Scope: One synthetic generator, one data draw, two conditions, three seeds.

## Core Hypothesis

With 40 training examples and 30 correlated features, adding L2 weight decay (lambda = 0.05) lowers mean test MSE relative to no weight decay. (This is the hypothesis under test, not a reported finding; analysis type: confirmatory.)

Rationale: Weight decay shrinks high-variance directions of the fit.

Predictions recorded before the first experiment run started:
- mean test MSE (ridge) < mean test MSE (baseline) across seeds

## Proposed Methodology (High-Level Technical Approach)

We study a linear regression model y = w^T x + b trained by minibatch stochastic gradient descent on the
mean squared error. Features are standardized using statistics of the training split only. The variant
adds an L2 weight-decay penalty lambda * ||w||^2 to the training loss, with lambda fixed before any run.
Both conditions share the data, preprocessing, optimizer, learning rate, number of epochs, batch size and
random seeds, so the only difference between them is the weight-decay term. The problem is synthetic:
correlated features generated from a low-dimensional latent factor, a sparse ground-truth weight vector
and Gaussian noise, with fewer training examples than would be needed for a stable unregularized fit.

Comparison (baseline_vs_variant): weight decay 0.05 versus no weight decay
- No weight decay (baseline): minibatch SGD without weight decay
- Weight decay 0.05 (treatment): minibatch SGD with L2 weight decay lambda = 0.05 fixed a priori

## Expected Contribution

A reproducible, provenance-tracked demonstration of the workflow; no scientific contribution about real data is claimed.
