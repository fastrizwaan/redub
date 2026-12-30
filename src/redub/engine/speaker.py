# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""WeSpeaker's ResNet293 speaker encoder, defined here so it can run on the GPU
without another runtime. Weights: Wespeaker/wespeaker-voxceleb-resnet293-LM."""
import torch
import torch.nn.functional as F
from torch import nn

REPO, FILE = "Wespeaker/wespeaker-voxceleb-resnet293-LM", "avg_model.pt"


class Bottleneck(nn.Module):
    def __init__(self, cin, c, stride):
        super().__init__()
        out = c * 4
        self.conv1, self.bn1 = nn.Conv2d(cin, c, 1, bias=False), nn.BatchNorm2d(c)
        self.conv2, self.bn2 = nn.Conv2d(c, c, 3, stride, 1, bias=False), nn.BatchNorm2d(c)
        self.conv3, self.bn3 = nn.Conv2d(c, out, 1, bias=False), nn.BatchNorm2d(out)
        self.shortcut = nn.Sequential()
        if stride != 1 or cin != out:
            self.shortcut = nn.Sequential(nn.Conv2d(cin, out, 1, stride, bias=False), nn.BatchNorm2d(out))

    def forward(self, x):
        y = F.relu(self.bn1(self.conv1(x)))
        y = F.relu(self.bn2(self.conv2(y)))
        return F.relu(self.bn3(self.conv3(y)) + self.shortcut(x))


class Encoder(nn.Module):
    def __init__(self, blocks=(10, 20, 64, 3), c=32, feat=80, dim=256):
        super().__init__()
        self.conv1, self.bn1 = nn.Conv2d(1, c, 3, 1, 1, bias=False), nn.BatchNorm2d(c)
        cin = c
        for i, n in enumerate(blocks):
            layer = []
            for k in range(n):
                layer.append(Bottleneck(cin, c << i, 2 if i and not k else 1))
                cin = (c << i) * 4
            setattr(self, f"layer{i + 1}", nn.Sequential(*layer))
        self.seg_1 = nn.Linear(feat // 8 * c * 8 * 4 * 2, dim)

    def forward(self, x):                      # (batch, frames, mel)
        x = F.relu(self.bn1(self.conv1(x.permute(0, 2, 1).unsqueeze(1))))
        x = self.layer4(self.layer3(self.layer2(self.layer1(x)))).flatten(1, 2)
        return self.seg_1(torch.cat([x.mean(-1), torch.sqrt(x.var(-1) + 1e-7)], 1))


def load(device):
    from huggingface_hub import hf_hub_download
    sd = torch.load(hf_hub_download(REPO, FILE), map_location="cpu", weights_only=True)
    m = Encoder()
    missing, _ = m.load_state_dict({k: v for k, v in sd.items() if not k.startswith("projection")}, strict=False)
    if [k for k in missing if "num_batches" not in k]:
        raise RuntimeError(f"Unexpected speaker model file: {missing[:3]}")
    return m.to(device).eval()
