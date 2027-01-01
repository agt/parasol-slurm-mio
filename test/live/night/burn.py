"""Keep one GPU busy for so many seconds, with a small network that learns: burn.py SECONDS. It fails if the GPU is missing or learns nothing."""
import sys
import time

import torch

torch.manual_seed(0)
net = torch.nn.Sequential(torch.nn.Linear(256, 2048), torch.nn.ReLU(), torch.nn.Linear(2048, 2048), torch.nn.ReLU(), torch.nn.Linear(2048, 1)).cuda()
rule = torch.optim.Adam(net.parameters(), 1e-3)
x = torch.randn(16384, 256, device="cuda")
y = x[:, :8].prod(1, keepdim=True).tanh() + x[:, 8:16].sum(1, keepdim=True)
first, end, steps = None, time.time() + float(sys.argv[1]), 0
while time.time() < end or steps < 50:
    loss = torch.nn.functional.mse_loss(net(x), y)
    rule.zero_grad()
    loss.backward()
    rule.step()
    steps += 1
    if steps % 50 == 0 or first is None:
        now = loss.item()
        first = first or now
print(f"{steps} steps, loss {first:.3f} to {now:.3f}")
sys.exit(not now < first)
