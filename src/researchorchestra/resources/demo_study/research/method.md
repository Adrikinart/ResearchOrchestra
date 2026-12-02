We study a linear regression model y = w^T x + b trained by minibatch stochastic gradient descent on the
mean squared error. Features are standardized using statistics of the training split only. The variant
adds an L2 weight-decay penalty lambda * ||w||^2 to the training loss, with lambda fixed before any run.
Both conditions share the data, preprocessing, optimizer, learning rate, number of epochs, batch size and
random seeds, so the only difference between them is the weight-decay term. The problem is synthetic:
correlated features generated from a low-dimensional latent factor, a sparse ground-truth weight vector
and Gaussian noise, with fewer training examples than would be needed for a stable unregularized fit.
