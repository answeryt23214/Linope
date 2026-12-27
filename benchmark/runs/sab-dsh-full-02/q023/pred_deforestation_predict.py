#!/usr/bin/env python3
"""
Predict and visualize deforestation risk from the proposed BR-421 road
in Rondonia, Brazil.

Risk logic
----------
1. Buffer the proposed road by 5.5 km.
2. Clip the corridor to the Rondonia state boundary.
3. Exclude legally protected forest and areas that are already deforested.
4. Map the resulting predicted risky area together with the source layers.

The script is standalone: it reads the four GeoJSON layers from
benchmark/datasets/PredictDeforestation and embeds a simplified official
IBGE boundary for Rondonia so that the map does not require network access.
"""

from __future__ import annotations

import base64
import json
import math
import textwrap
import zlib
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image, ImageDraw

try:  # Optional: gives the exact SAD69 -> WGS84 datum behaviour of PROJ.
    from rasterio.warp import transform as _rio_transform
except Exception:  # pragma: no cover - pure-Python fallback is used instead
    _rio_transform = None


# ---------------------------------------------------------------------------
# Paths and settings
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "PredictDeforestation"
OUTPUT_PATH = BASE_DIR / "pred_results" / "predictedRiskyArea.png"
BUFFER_M = 5500.0  # 5.5 km

# Final map raster resolution (the figure is downsampled from a 2x supersample)
MAP_WIDTH_PX = 2500
SUPERSAMPLE = 2


# ---------------------------------------------------------------------------
# Embedded simplified state boundary (IBGE, codarea 11 = Rondonia)
# Stored as zlib-compressed whitespace-separated "lon,lat" pairs.
# ---------------------------------------------------------------------------
_RONDONIA_BOUNDARY_B64 = """
eJxdXFu2LKkKnModQPdZyFPnP7GLRpBn7/6NQkAERDTr39Q/vqr++XfZn7X2+d+/D3EBotsfYuc4aWwQJY35BrI1iAiR0gTiUkBi
RrkZEI8ZVQuIScwoAaKL0kNJs3KP9HiInmOkkQSynfNyjtKsQ+QQ8RgklIhQ5xXQWfUQ0UXOyym9zQFE1lhs9BHR3/qsI5QVBvus
2jrWwEzX/ixvSpqQsTw4r8xFhLNYORqac1Qs0sQaZCwfB/Nqs1CfHBqbefnBKreIGp0pXQ44a8+HNAEajQ0a2YF56ablZTtWR4/A
YpJHiAS8TqKI7K1EEhpauyYQU8gyM1hVVkFW/0LOrRCQeN67/pyi/1g9+1ykoI/tvYCkEjmLSNET2iM4yjc09BXk7OKkqQNkcabt
4PWQfYyjTECzt5Emcg+CWfh5s2gkN+YeuiG9jUrEnp0bcTHSlABpoaQ55LNqDQ10riNCGupc44dhJkQSc4/2USBBi4U/f77IoiwV
cu7AJ5LQMI8REdo5cw8SRILrFWvDYulBnYX2SVWOWp5Ecix2MIsUrk77PvhEJTT0vZPIWFU4Kkp9pJMm8kNg+VZ+5k6LeR7yiYCd
XZj9Pqu6MHJ7BUFj+8wsDuZlwVzXiQ2yzE78tpgJc0LI4igJet1OcO4URY8qrlcHEZGth0hwTUXBWYtx2nYm4jPqDGez0TDgG6qz
7ibQWaXGVxkX6zAKwpLInhXUKiI11kho2K7KUYs+1mlHZxT0WW2g/yCas+5c0x49/kxPkDNrMTOVQ+l+AhaT/SG0j6T9x2KSMr6x
IEt8jQ05LzHauWOZo4I+1pyTo5jrvDcpIJ1zidSNHflzzo7fHi5yvlk4R+nYeQlpZpXjZdrmsykr/HnURcZi9iKukSyf9TpAgjta
xCKiNnxkkIn33ED2eFT2HglEdxI5mNdeguhOxI50tmEUZAY0rGQU5H4ZuxHh/t4pRYAsekJWAskzsjrJcJRSVtIauRnd2RXMIEIN
g8jUJHEUfHJ2xijHLKJYNUVyVJvXx85OZCLXkqN6T5osYUQmmhZXpw0/OertcdIbx/7yGGh89jjPhRVsEvpPOJGaPaWdhAjrBCvq
bBNxlvQ6m+rCTD8ajkKGbKR15d490j+kuDodptzNa6QrbdiJhLKU+VAtiAj3i952YEPNPdVggLPuqdA60IBUTUWkRRrHWnThgRXU
YE7ooCbinLtgP22k0w0Q7KcX4X4qUrB818iXRm9RQSSePo2kE7E3r0sjsOFCldJIHOjcQRBAUFHLn06i6yG9yOAjyJl6t36MkgzI
6iAqIht8emdDDEp7LRHGsuSroxrJoqxUjopByiGrjB7eiUSAiA+fAM3d1kcWkWScig9NrhjEgTi9RXRDnxyPEuxxjcjQiMHOPZv2
nzidtVYOsoDUqwbvqDv3i3gVaQ5H6Yb03vr1Ifsk7Iy96SEbFusdNoG4A/EsjnJazPV61EXWxkxtU/pe9A2rm1cbqaOYaRsVo6rc
idyM/aQrRvXRIaDzEnBu8wRpDubexb8NQppFDVsU+Eht8kmFVXspnQj5dCFNmjrQR15+fjT01T7B5NDcUV3cnmXDR4BsHz6vxr6F
9KwF9p2LCNdrC2mcdj77ZbZ1lSef/Sz/Cmn6mDzvvYU0M1sXVk6k6Jn1zoOvkBbGl5FmMc/LIZ863HeapojYIIGZVloxchV8Ks7Q
FBE/lLWSfHRo1vOWizD7LVRNjSxllpADfTpQgqMcSJw1iBDZymg67kTiTCaBzr0l+dDAhp3zJk4L+oRTuhjXqyuZHMQe0nUL5tX1
phBJ4eoERnUBTE+ohCx/++lFghbzia9Wh3xUEQXHOAtXK3qvYBadOylLKctycRSy6C2SNznry/zrnhCpTxzMVJ+3wJ9hw97ez/gz
1kLt87oFPipGWenQuRM+vfcE+PR5VwYhjTO3NGfS2NljH3jmUqXOm37Yy03pZylpuOPLOk7kzHrRhr3FcU2NftgZYLI6/bC9j94y
0dTOvycKKGvJHl/lKKGP9RmLNDI7Whwjn2BcVDoR1lrrrJh5YVSfC0bW4p5r+3AU95ReQBk+s3fLJsIo6BMwZfWisE6gxdqxWaWM
j/WmOVWK0GKyp/6xsQY17MN+EuGO1gf6RVnHWWv5SGeNxOrrlvG0qq9NzlMbuyc5O+uoruLIR0dWvkr4FuRzGo13on8lOs4O4c9/
5LYseD61GVUHNX9X6AHED0++6/W+GkF0N6JvFo2IOZEAnx08AQVyZiPCzglrUbkZkpwloGGhsrrJwT4Ep35HRX358BznZZt8amiG
s7Mn08UtpJexe+DwMblZlAj6kCj1hw/mnnGcow6kp7Ob4fvtX7eMZ2/HkbUamVNb88GoyEN9MjGvcJ7NvTZpbH3SMa8+tZFPLiJz
Gu0DJtaiK+LpJywi6AReOxv06XNGzgqCjxl7IH1kwCxMecbv8xM0NGH/J1Brdcgc9ojYA7nl7tcDIR/VHMQxL5XxqFBw7knQE1Ax
3sBf029Z4LPi47Mhq0tZznQ7VrmP3dNdCSI2suzG8vkRBHrNfFMn+0phd9XPFNiX4hbGd2PJmiH1AJuw0QAPGd1kPx577zH5Xd4G
lP2aePvfBf6GzLlAIee9WHyafq7fQ+IBNqpnPsW6EPAxbT5g/V2z9QApHaYApqcYpg5gTVjGUyzPIsWriBro+m5c7M22Y4A+VwVA
PyfkEB0TvtqngcWWhB/M9i7ZDHmT6yl8yeApFsnOXXstAB1ne9vxuX1E4+QOgKVDQabCSGy/enr4niRU+1F0hTEerASM67IXhsQh
j0gAOBC+NIohi92VPso8E7oYmcZ+s+2j30iBj3W0cbYHK9cAu5IvIhsItsY6IsAjmWdSYVMzJsJccClbMTz0rUt7eA0PA8B1SYNN
tXykbFAEu0nxzgIXSJmABlOrMfLBEN8THlhbdfYCe8d4PNa0mzveAXx7SsTTY9kai8WbvhwdL7x5bXdU5iTwuw01YGTaS6gPUBmH
0UfR+8OE2M2f+0fM+Q2Pfav28Y8btw2Mw/RQuUAdHxPeuTQQswwmAJThkWUAhC3Meg3UC9BitW4m3X96rdkS7/T9gBNKQBaGnGma
O5j69Odf1/ECDPVt+WbbVQdvAhxSqpgdepMXTI6u3TX9s+meufRuDYrkyh2Jp9gu+lgXLrDYXnPbcQCU8driXcdcgDvAOQWmcy0n
ugzLMLcqtjDbw8uiPvNAdey7ess1qs5Lw/Uy7lso3i8FgE6OvADz/Ra71sZNTW8lm0aei6x4YrN4/6Qiz4TpziEnMAS74uWRSYB6
bDhMnLkHfB3In8C7WmmgAjx0HwzZnIsezDYlqEcdAHp4TbhhsTTaw4yKyQkCWIbYVKxP3I8icLS8FAWxK8kjXADQhGjG7VtikSKh
R1eXvAhNBJAd3r1ZwWKGxrLec9lzKcvi7W4GKIxrG2v/HtJJegEwSOkN+Jmw50jg3dk8APaIRLx0HhMCiP3emLFysRFzivrhNm0Q
UVoKHukHPKzA425nF+giBNPPnW8uq3iD2pH9LNYnKSMFJtdlr5MCTtdHEAKv3bJvHoMe5bC6DI8Ok6e6aALYS0ChpNjvgqpulQ6r
77xe2EC9Q/nrfyuAR/GADR5vLrcjjSCUvQbQZ6A+zysBTl+fO7zWNyjiBZDdVIPpIyovAF9XXEfazYFPbG8AQQrEi6I12UAZllIF
UuqdRq9/GCj226MawD1oAwWnU9RSdjszBxQv4xo7WJfphthji4BDynGHjxlnexz+YbvA9BQm1yeqGuBJcWwnDYQVgE2xjLnmTbEO
PTzUyMPe5Bz95Qv4m35vlaOHIUxRHT/FkD/QtrZ7EaIADpkqtoJOKCMWexSTwZWCjY9tHLueAx47KOUg4yYO835bokgo+lyqgZXP
QO04BcDg64ns4LdtfZBggxSxCbyXFH4PvkjBeNjh970CdrGVGLJMDjdPBcAduXCaugB5VA4P7Pt9EuOQ2Nhw3IYHVr9NuQiwVIiN
yeGZwy0mBHNRg5HPa/9eIBD7Z1N1W0jBnRwCANNWb4AbgCBtHdRjlwIBdJRindHQYQqgF5k8NsQGN4teHzDFFfIPPXrXeOWXYLH9
Vn2v6O0FI+A4JggOIw28ZumlcDDNTcVmKfMg0bcU6NHVzSvQBGHaQOLY1ACG1Otl3CFcl23kgW6H37gFj8W17biFpm5gelYZgUUg
Xknb+z+kdIi9UvI6DinOo+hiy0iBA42ireAM01vSLlKkohzF9ZozGi7w9oZoS6GAN3lS4qqM0lpfSXspUI6av4o+7nkStTZuWC4A
1XuX3QDCcCrAbW4DL6Fc4F2ext0TeEx49UcDG8cE1+CQd218jxoKsXhFc64nQcp6O9AdUmC6CmL7qAGm62C2Xa4bAcFcUMPEO4dj
+pyLrrVhwgOmbf3iqQD20NfpuxQCpua0GNwy7h0dxKphLlYFxdShmL1C8eqxIaVNCgqjHm0YaKqcfu+dGIKS5QI4jBg24HilCmYr
pIhMWl1JYbA68noD5jjPvcsODAFQQrHJlUMKju/A66WUctAi8DIAfeBV8hAC1MNpwlAcvFtjLEP4xhBNDtl74VxpWOwUHBIdJVzc
UAdgdEsUNU8KNE0eNDsVwkC5l+BILAQOLMYXBdG5GMsQOPDGfWiDIcmlrMD5NsKSAM/ZSYdp+xQP75BSB0mJO1DcZp0QwJC9NqUo
VN+vY3heBxIADRQ2FA6bxqz+fm2+M68a4p5fEB6bPnYoxd/93AVsjcWgWJ9WjFa/FHkLM3rQa2Hn7bE6I9sBBJKS4wlP3s46Q31j
yCrjQjmGqNDpsNgNOE7ijl5O3ueDm9kBPPSgIeLobuQXhI6787yNOcwWx5W8d+hMKAIpNg6DdJG3J2g/XCpf/qJi0KPnwLk8P83X
5gDFAmBc296pyfTAQO1j0LRLps1ODTR1A9M+9lMK+0H57kQb6LFP08TTu3xvRR6AFJz3qINGVZGi658nNtOhWJe4z0C5uXK52WPD
u668TS500DrnPKAUjYj26AUg0CCqFGjaaYwURoqtaKnFTgJQvdBBy1vRo9e3aKBUzGWfAQSdq40GwJ0c9oZ7AAdQm0Mcc5meUicJ
8Oj8QYBOFw4v3Lipy9v/EFCMFBq5w4UUoqTQxXVBdbE3na6FAECCzZsDnwk3WlkNpFNsbC42ebzb7ecOQ2Hk0R6MyamQIgmcpBca
eXCx73NLAD6uzSHGADL2C7dpMl5I4Q6xSl/fRptqcC7G6ffhsLBydBhlI7OHAFjHn39snVA/SFvtBMbYp1ixAVAH1SwlXsveTm+Q
qSp7wQt6LJHpBRcB1HQb9yudgw6XcimzVCEp1aHFZBfFMhlI2G+mYgPsM6kP7rDoY7KQgveaXChYuYLjBu9s3/Sd+XRmW4cA9pcq
7lHHEaYMsZuTUaHwAcnN2qhQKrjfnveC41KwDmqXPqRA5t8sejtMuTckEn0z3UMRNDJ3oERfu9eFPFgFN8ANZyWleHEXQz7tczeZ
LjbcSylWUBcWHlPdndBGLLfGSSjJQqDrRFD4t5tSdaMeldiSaiqlKpRfFdzWypMutYK7+lBM7bA525HSRw8uw8ZcSmZdbAAqVrPv
cxOvPWIXKuktU3+coMMoKLLWKAZ7ZGCfqzNVjpfTQCxqgnlMKn9R9Nw4xIohxpXLSShTO0yzfBuLqxQ4zFbW/L2Hg0LrA+D8zmNC
sAzc6MLFTcGkGB5x/Ed4xL1F41w2eRijAe9k495q0B0MBgrhdrI5uRBaTA8A33QptAcvcLitGSbn4zDLpgrGupRMSesQm2cqWNYf
maxxrTbvgYoFfND5VSDWuIsVbhMuoJMuwKOPT0zBh0eNjZuzDrXiEF7HCdfFeCNxjCXc7RThCk90xhxcVkos2L1ruD1XgRz1drZ7
XShyiBSuHfucLKMMRumieqblvOLkYckOL1it5tiCh3P37v7MuUUw6qshXXid6tid4m55pMk4RE7xMpca+qLOfXQaZAevgGfthVft
EQwXO7xgjb98Ehom2ix3FC/fE8/p494zGS+yZzWd1+i5x6pOWTUlub0K/CJoaF0+EbyOZ6RZ0s51eJ6ylzXvBb3yNKAV0LlzMKTr
y2j3wYCuzdXhLO5LYCDBS3w8A7vI4ZMPmTMT1329Azpl8YlOr//nhN+zEGpo85RlfbOY5yXm9I3g46i1ubP1oTwH+fyQfI7Fbxqd
I6sFHxrpoh/a25ku4jwcmfEJnC1uI4pPGy7CoNfDJyhma8LPB9nDZx41RY195tGXcJW71MCoWPEd/0ljzBYdpHzi5fTMPiNyVHEH
ViXnFOqjxicxqcxtuvg4KoNNEQ0+2+tjKGc6T6pq1kKVz4G6cIAN1y4+nIsE51WcO8vyS2NElJbvykiJcF4dwZQlNV2bM4/02ECQ
d5S9T/uS52EJytq4zr39oj2PBqfZs2ifzg3QsLMXnzU6E7sYZZ1gbSDjLZ1zv7YSHzFuVgd8zvru1UgzPn+OoRfXYcFHlTiR3iYY
n6E2MdtizgdCf0et4gPO6dfubUU+bNltmyedi53BjU9j3rUe+3wyNDjd+d2o8ZxVUBb5feDKh6CHnb1G8KB04ZrUX+EOBCt4ZZkT
YRtyv2ud9b4CQ0+1SoYzdS48R7yPV9ndbZ8lZ08hzcZMFy6+/d7J8slrcF5d9XAUnnBfZPiIcJTyobWg3mtEOEqmuZrI2FfDJM0q
ynIl58WnvKu+Hu3G6ixcWdzOLy2veHhwm8O0RiNsKAc9QVHF+H2aQgT3S36bV5ClhzPt5MCnxbbYdn517XtIbJuj+JS3cyf5JJ9M
22Yv1oUa3j7dQ+xdsl0kNnS+LyeJcF56+MTdM4eGj5+7ViXN5sPm22gDojV8uKbrJEcVO7+r6IeevLNo8x7yoUetdD78XvTeFc4n
3Eu/SwnK2mx2d+XFmRZn2ilzkYbr3rmcj8yFNwSyacMu6RYRPqK+SwAkGJV+KF2csjpjcxTy6h11lMg8X1/0Z2aJZzHeX8XIMl4K
HnwQcWl4k9b1ms0K4vqpT77UJw2XWnvt9XOV7R56SIPnCnZvOclH565wHn67806ujNnGjReMeRhNjk9E79c39MOWznvLV0E+yxsv
P9douAM644UO5gU+93suIB647+MzuXuXzJm6UcNIdyJcr5hr1NuuA4LjXCPOrJVzs+pG++RI7xkTWQJZtumHif3rfjUjg/BG0pzZ
JoNXozox2DUbrjF1PhxIRMr92oXRnXjkeWnoLYmO9xvFDyKSl53cu9+nFrCqTgboig+rrMLPFvi5k91HufPxBe9q+WmeTg1wv/8N
Snfekq5kRkoNjkp6eK4Z5YzlPurBGkvXIPSxtWxkcU3l8HOMtHWIMAoSB8H7zQ4/ZEh8On1pxqrF2/NOYxyFt3h3FK1ai5fQgoeg
em87YcPe/jCqUKHZ/XyPo4J2FmPE1eaFuChtyEP1Rei97KnY3XyNCO/m5R0jL6KH+kjxA595EXM2d8/OnXhY0RsR+eAp3/2qyJQ0
hRcMvYBCGicf426150PyMzpvPEjWWwiRT+xNhFl0F0ft4iqfxbcy25mfz3yQvucDn4PXZXeC1OcYn2Xs+XiHF77PLLDzSX4SXof7
xTn89L6Kn5aL0D41n+LK+8jlIcrPuPDU4D7f4CdjrKPeF0z49EyUT01KY0bxg/3vU8Hmw6ckf/WZ9yjl1Bn9qOeQnHsGX6R4zOdg
XIuc/f3sQ1k2n3rhAbC+Z0ScF5+YdHhRH3zC9p7HDML16ixK+2iSz5pRznmF83N4qXmIo2OfDDxWiU/W5pr6no/jah4J7aGJ+VOI
4l8l3G9JiPAvBbpUJ02M9LRB+OmrFOd+X21S+lpEFjmjjrqbCz917xAmn9eEeDR8tOXGzzZlnj79+iOL/wN3jdem
"""


def load_embedded_boundary() -> np.ndarray:
    raw = zlib.decompress(base64.b64decode(_RONDONIA_BOUNDARY_B64.replace("\n", "").replace(" ", "")))
    text = raw.decode("utf-8")
    return np.array([[float(v) for v in pair.split(",")] for pair in text.split()], dtype=np.float64)


# ---------------------------------------------------------------------------
# Coordinate transformation: WGS84 / SIRGAS geographic -> ESRI:102033
# South America Albers Equal Area Conic (metres, equal-area).
# ---------------------------------------------------------------------------
_ALBERS_A = 6378160.0
_ALBERS_F = 1.0 / 298.25
_ALBERS_E2 = 2.0 * _ALBERS_F - _ALBERS_F * _ALBERS_F
_ALBERS_E = math.sqrt(_ALBERS_E2)
_PHI1 = math.radians(-5.0)
_PHI2 = math.radians(-42.0)
_PHI0 = math.radians(-32.0)
_LAM0 = math.radians(-60.0)


def _albers_q(phi):
    sin_phi = np.sin(phi)
    e = _ALBERS_E
    return (1.0 - _ALBERS_E2) * (
        sin_phi / (1.0 - _ALBERS_E2 * sin_phi * sin_phi)
        - (1.0 / (2.0 * e)) * np.log((1.0 - e * sin_phi) / (1.0 + e * sin_phi))
    )


def _albers_m(phi):
    sin_phi = np.sin(phi)
    return np.cos(phi) / np.sqrt(1.0 - _ALBERS_E2 * sin_phi * sin_phi)


_M1 = _albers_m(_PHI1)
_M2 = _albers_m(_PHI2)
_Q1 = _albers_q(_PHI1)
_Q2 = _albers_q(_PHI2)
_Q0 = _albers_q(_PHI0)
_ALBERS_N = (_M1 * _M1 - _M2 * _M2) / (_Q2 - _Q1)
_ALBERS_C = _M1 * _M1 + _ALBERS_N * _Q1
_ALBERS_RHO0 = _ALBERS_A * np.sqrt(_ALBERS_C - _ALBERS_N * _Q0) / _ALBERS_N


def _albers_forward(lon, lat):
    lam = np.radians(np.asarray(lon, dtype=np.float64))
    phi = np.radians(np.asarray(lat, dtype=np.float64))
    q = _albers_q(phi)
    rho = _ALBERS_A * np.sqrt(_ALBERS_C - _ALBERS_N * q) / _ALBERS_N
    theta = _ALBERS_N * (lam - _LAM0)
    x = rho * np.sin(theta)
    y = _ALBERS_RHO0 - rho * np.cos(theta)
    return x, y


def project_lonlat(lon, lat):
    """Project geographic coordinates to ESRI:102033 (metres)."""
    lon_arr = np.asarray(lon, dtype=np.float64)
    lat_arr = np.asarray(lat, dtype=np.float64)
    if _rio_transform is not None:
        try:
            x, y = _rio_transform(
                "EPSG:4326", "ESRI:102033", lon_arr.tolist(), lat_arr.tolist()
            )
            return np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
        except Exception:
            pass
    return _albers_forward(lon_arr, lat_arr)


# ---------------------------------------------------------------------------
# GeoJSON helpers
# ---------------------------------------------------------------------------
def load_geojson(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def extract_polygons(collection: dict) -> list:
    polygons = []
    for feature in collection.get("features", []):
        geom = feature.get("geometry")
        if not geom:
            continue
        geom_type = geom.get("type")
        coords = geom.get("coordinates", [])
        if geom_type == "Polygon":
            polygons.append(coords)
        elif geom_type == "MultiPolygon":
            polygons.extend(coords)
    return polygons


def extract_lines(collection: dict) -> list:
    lines = []
    for feature in collection.get("features", []):
        geom = feature.get("geometry")
        if not geom:
            continue
        geom_type = geom.get("type")
        coords = geom.get("coordinates", [])
        if geom_type == "LineString":
            lines.append(coords)
        elif geom_type == "MultiLineString":
            lines.extend(coords)
    return lines


def project_polygon_rings(polygons: list) -> list:
    """Project every ring of a list of polygons in one vectorised call."""
    ring_arrays = []
    for poly in polygons:
        for ring in poly:
            if len(ring) >= 3:
                ring_arrays.append(np.asarray(ring, dtype=np.float64)[:, :2])
    if not ring_arrays:
        return []

    lengths = [len(ring) for ring in ring_arrays]
    stack = np.vstack(ring_arrays)
    x, y = project_lonlat(stack[:, 0], stack[:, 1])
    split_at = np.cumsum(lengths)[:-1]
    xs = np.split(x, split_at) if len(lengths) > 1 else [x]
    ys = np.split(y, split_at) if len(lengths) > 1 else [y]
    projected_rings = [(xs[i], ys[i]) for i in range(len(lengths))]

    projected_polys = []
    ring_index = 0
    for poly in polygons:
        new_poly = []
        for ring in poly:
            if len(ring) >= 3:
                new_poly.append(projected_rings[ring_index])
                ring_index += 1
        if new_poly:
            projected_polys.append(new_poly)
    return projected_polys


def project_lines(lines: list) -> list:
    """Project every polyline of a list of lines in one vectorised call."""
    arrays = [np.asarray(line, dtype=np.float64)[:, :2] for line in lines if len(line) >= 2]
    if not arrays:
        return []
    lengths = [len(arr) for arr in arrays]
    stack = np.vstack(arrays)
    x, y = project_lonlat(stack[:, 0], stack[:, 1])
    split_at = np.cumsum(lengths)[:-1]
    xs = np.split(x, split_at) if len(lengths) > 1 else [x]
    ys = np.split(y, split_at) if len(lengths) > 1 else [y]
    return [(xs[i], ys[i]) for i in range(len(lengths))]


# ---------------------------------------------------------------------------
# Raster mask drawing (Pillow, supersampled for clean edges)
# ---------------------------------------------------------------------------
def pixel_scales(size, extent):
    width, height = size
    xmin, xmax, ymin, ymax = extent
    sx = (width - 1) / (xmax - xmin)
    sy = (height - 1) / (ymax - ymin)
    return sx, sy


def xy_to_pixels(x, y, extent, width, height):
    xmin, xmax, ymin, ymax = extent
    sx = (width - 1) / (xmax - xmin)
    sy = (height - 1) / (ymax - ymin)
    px = np.rint((np.asarray(x, dtype=np.float64) - xmin) * sx).astype(np.int32)
    py = np.rint((ymax - np.asarray(y, dtype=np.float64)) * sy).astype(np.int32)
    return list(zip(px.tolist(), py.tolist()))


def draw_polygons_mask(size, projected_polygons, extent) -> Image.Image:
    width, height = size
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    for polygon in projected_polygons:
        outer_x, outer_y = polygon[0]
        outer_pts = xy_to_pixels(outer_x, outer_y, extent, width, height)
        if len(outer_pts) >= 3:
            draw.polygon(outer_pts, fill=255)
        for hole in polygon[1:]:
            hole_x, hole_y = hole
            hole_pts = xy_to_pixels(hole_x, hole_y, extent, width, height)
            if len(hole_pts) >= 3:
                draw.polygon(hole_pts, fill=0)
    return mask


def draw_lines_mask(size, projected_lines, extent, width_px: int, joint=None) -> Image.Image:
    width, height = size
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    for line_x, line_y in projected_lines:
        if len(line_x) < 2:
            continue
        pts = xy_to_pixels(line_x, line_y, extent, width, height)
        if len(pts) >= 2:
            draw.line(pts, fill=255, width=width_px, joint=joint)
    return mask


def draw_buffer_mask(size, planned_xy, extent, radius_m: float) -> Image.Image:
    width, height = size
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    pts = xy_to_pixels(planned_xy[:, 0], planned_xy[:, 1], extent, width, height)
    sx, sy = pixel_scales(size, extent)
    radius_px = radius_m * (sx + sy) / 2.0
    r = max(1, int(round(radius_px)))
    draw.line(pts, fill=255, width=2 * r, joint="curve")
    for x, y in pts:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return mask


def draw_boundary_mask(size, projected_boundary, extent, width_px: int) -> Image.Image:
    width, height = size
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    pts = xy_to_pixels(projected_boundary[:, 0], projected_boundary[:, 1], extent, width, height)
    if pts:
        pts.append(pts[0])
    draw.line(pts, fill=255, width=width_px, joint="curve")
    return mask


def downsample_mask(mask: Image.Image, size) -> np.ndarray:
    if mask.size != size:
        mask = mask.resize(size, Image.Resampling.LANCZOS)
    arr = np.asarray(mask, dtype=np.float32) / 255.0
    return np.clip(arr, 0.0, 1.0)


def blend_rgb(canvas: np.ndarray, mask: np.ndarray, color, opacity: float = 1.0) -> None:
    rgb = np.asarray(color, dtype=np.float32) / 255.0
    alpha = np.clip(mask * opacity, 0.0, 1.0)[..., None]
    canvas[..., :3] = canvas[..., :3] * (1.0 - alpha) + rgb * alpha


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    # Colours
    COL = {
        "outside": (255, 255, 255),
        "base": (244, 241, 232),
        "protected": (42, 157, 92),
        "deforested": (216, 155, 106),
        "buffer": (255, 166, 77),
        "risk": (214, 40, 40),
        "roads": (60, 68, 79),
        "planned": (29, 78, 216),
        "boundary": (20, 24, 32),
    }

    # Load layers
    planned_gj = load_geojson(DATA_DIR / "planned_road.geojson")
    deforested_gj = load_geojson(DATA_DIR / "deforestedArea.geojson")
    protected_gj = load_geojson(DATA_DIR / "protectedForest.geojson")
    roads_gj = load_geojson(DATA_DIR / "roads.geojson")

    # Proposed road is already stored in ESRI:102033 (metres)
    planned_lines_xy = []
    for line in extract_lines(planned_gj):
        arr = np.asarray(line, dtype=np.float64)[:, :2]
        if len(arr) >= 2:
            planned_lines_xy.append(arr)
    if not planned_lines_xy:
        raise ValueError("No planned road geometry found.")
    planned_xy = np.vstack(planned_lines_xy)
    road_length_km = (
        sum(float(np.sum(np.hypot(np.diff(a[:, 0]), np.diff(a[:, 1])))) for a in planned_lines_xy)
        / 1000.0
    )

    # State boundary -> ESRI:102033
    boundary_lonlat = load_embedded_boundary()
    bx, by = project_lonlat(boundary_lonlat[:, 0], boundary_lonlat[:, 1])
    boundary_xy = np.column_stack([bx, by])

    # Map extent with a small margin around Rondonia
    xmin, xmax = float(bx.min()), float(bx.max())
    ymin, ymax = float(by.min()), float(by.max())
    pad_x = 0.022 * (xmax - xmin)
    pad_y = 0.022 * (ymax - ymin)
    xmin -= pad_x
    xmax += pad_x
    ymin -= pad_y
    ymax += pad_y
    extent = (xmin, xmax, ymin, ymax)

    map_w = MAP_WIDTH_PX
    map_h = int(round(map_w * (ymax - ymin) / (xmax - xmin)))
    ss_w, ss_h = map_w * SUPERSAMPLE, map_h * SUPERSAMPLE
    final_size = (map_w, map_h)
    ss_size = (ss_w, ss_h)

    # Project vector layers
    print("Projecting and rasterising layers ...")
    projected_deforested = project_polygon_rings(extract_polygons(deforested_gj))
    projected_protected = project_polygon_rings(extract_polygons(protected_gj))
    projected_roads = project_lines(extract_lines(roads_gj))

    # Build supersampled masks
    print("  boundary ...")
    state_mask_img = draw_polygons_mask(ss_size, [[(bx, by)]], extent)
    boundary_mask_img = draw_boundary_mask(
        ss_size, boundary_xy, extent, width_px=max(2, int(round(2.0 * SUPERSAMPLE)))
    )

    print("  deforested area ...")
    defo_mask_img = draw_polygons_mask(ss_size, projected_deforested, extent)

    print("  protected forest ...")
    prot_mask_img = draw_polygons_mask(ss_size, projected_protected, extent)

    print("  existing roads ...")
    roads_mask_img = draw_lines_mask(
        ss_size,
        projected_roads,
        extent,
        width_px=max(1, int(round(1.05 * SUPERSAMPLE))),
    )

    print("  planned road and 5.5 km buffer ...")
    planned_core_img = draw_lines_mask(
        ss_size,
        [(planned_xy[:, 0], planned_xy[:, 1])],
        extent,
        width_px=max(2, int(round(4.0 * SUPERSAMPLE))),
        joint="curve",
    )
    planned_case_img = draw_lines_mask(
        ss_size,
        [(planned_xy[:, 0], planned_xy[:, 1])],
        extent,
        width_px=max(3, int(round(7.0 * SUPERSAMPLE))),
        joint="curve",
    )
    buffer_mask_img = draw_buffer_mask(ss_size, planned_xy, extent, BUFFER_M)

    # Downsample masks
    state_a = downsample_mask(state_mask_img, final_size)
    boundary_a = downsample_mask(boundary_mask_img, final_size)
    defo_a = downsample_mask(defo_mask_img, final_size)
    prot_a = downsample_mask(prot_mask_img, final_size)
    roads_a = downsample_mask(roads_mask_img, final_size)
    planned_core_a = downsample_mask(planned_core_img, final_size)
    planned_case_a = downsample_mask(planned_case_img, final_size)
    buffer_a = downsample_mask(buffer_mask_img, final_size)

    # Area statistics (the projection is equal-area, so pixels have equal area)
    pixel_area_km2 = ((xmax - xmin) / map_w) * ((ymax - ymin) / map_h) / 1_000_000.0
    inside_b = state_a >= 0.5
    buffer_b = (buffer_a >= 0.5) & inside_b
    protected_b = prot_a >= 0.5
    deforested_b = defo_a >= 0.5
    risk_b = buffer_b & (~protected_b) & (~deforested_b)
    buffer_area_km2 = float(buffer_b.sum()) * pixel_area_km2
    risk_area_km2 = float(risk_b.sum()) * pixel_area_km2
    overlap_area_km2 = max(0.0, buffer_area_km2 - risk_area_km2)

    # Compose the map as an RGBA/RGB raster
    print("Compositing map ...")
    canvas = np.ones((map_h, map_w, 4), dtype=np.float32)
    canvas[..., 0] = COL["outside"][0] / 255.0
    canvas[..., 1] = COL["outside"][1] / 255.0
    canvas[..., 2] = COL["outside"][2] / 255.0

    base_rgb = np.asarray(COL["base"], dtype=np.float32) / 255.0
    canvas[..., :3] = canvas[..., :3] * (1.0 - state_a[..., None]) + base_rgb * state_a[..., None]

    # Deforested land and protected forest
    blend_rgb(canvas, defo_a * state_a, COL["deforested"], 0.92)
    blend_rgb(canvas, prot_a * state_a, COL["protected"], 0.93)

    # Full 5.5 km corridor, then the newly at-risk subset
    blend_rgb(canvas, buffer_a * state_a, COL["buffer"], 0.34)
    risk_a = np.clip(buffer_a * state_a * (1.0 - prot_a) * (1.0 - defo_a), 0.0, 1.0)
    blend_rgb(canvas, risk_a, COL["risk"], 0.72)

    # Existing roads, proposed road (with white casing), and state boundary
    blend_rgb(canvas, roads_a * state_a, COL["roads"], 0.58)
    blend_rgb(canvas, planned_case_a, (255, 255, 255), 0.95)
    blend_rgb(canvas, planned_core_a, COL["planned"], 1.0)
    blend_rgb(canvas, boundary_a, COL["boundary"], 0.95)

    map_rgb = np.clip(canvas[..., :3] * 255.0, 0, 255).astype(np.uint8)

    # ------------------------------------------------------------------
    # Figure layout
    # ------------------------------------------------------------------
    print("Drawing figure ...")
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.edgecolor": "#d1d5db",
            "savefig.facecolor": "#fbfbf8",
        }
    )

    fig_bg = "#fbfbf8"
    map_w_in = 10.0
    map_h_in = map_w_in * (ymax - ymin) / (xmax - xmin)
    fig_w_in = 14.4
    fig_h_in = map_h_in + 1.86
    fig = plt.figure(figsize=(fig_w_in, fig_h_in), dpi=200, facecolor=fig_bg)

    left_in = 0.52
    bottom_in = 0.62
    ax = fig.add_axes(
        [
            left_in / fig_w_in,
            bottom_in / fig_h_in,
            map_w_in / fig_w_in,
            map_h_in / fig_h_in,
        ]
    )
    ax.imshow(
        map_rgb,
        extent=(xmin, xmax, ymin, ymax),
        origin="upper",
        interpolation="bilinear",
        aspect="equal",
        zorder=1,
    )
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.axis("off")

    # Scale bar (100 km)
    sb_x0 = xmin + 0.045 * (xmax - xmin)
    sb_y0 = ymin + 0.052 * (ymax - ymin)
    bar_total = 100_000.0
    bar_seg = bar_total / 2.0
    bar_h = 0.009 * (ymax - ymin)
    label_dy = 0.016 * (ymax - ymin)
    ax.add_patch(
        mpatches.Rectangle(
            (sb_x0 - 0.022 * (xmax - xmin), sb_y0 - 0.030 * (ymax - ymin)),
            bar_total + 0.075 * (xmax - xmin),
            0.077 * (ymax - ymin),
            facecolor="white",
            edgecolor="none",
            alpha=0.82,
            zorder=20,
        )
    )
    ax.add_patch(
        mpatches.Rectangle(
            (sb_x0, sb_y0), bar_seg, bar_h, facecolor="#1f2937", edgecolor="#1f2937",
            linewidth=0.6, zorder=21,
        )
    )
    ax.add_patch(
        mpatches.Rectangle(
            (sb_x0 + bar_seg, sb_y0), bar_seg, bar_h, facecolor="white",
            edgecolor="#1f2937", linewidth=0.6, zorder=21,
        )
    )
    for pos, label in [(0.0, "0"), (bar_seg, "50"), (bar_total, "100 km")]:
        ax.text(
            sb_x0 + pos,
            sb_y0 + bar_h + label_dy,
            label,
            ha="center",
            va="bottom",
            fontsize=9,
            color="#111827",
            fontweight="bold",
            zorder=22,
        )

    # North arrow
    nx = xmax - 0.065 * (xmax - xmin)
    ny = ymax - 0.095 * (ymax - ymin)
    arrow_h = 0.070 * (ymax - ymin)
    ax.annotate(
        "",
        xy=(nx, ny + arrow_h),
        xytext=(nx, ny),
        arrowprops=dict(
            facecolor="#1f2937",
            edgecolor="#1f2937",
            width=4.5,
            headwidth=13,
            headlength=17,
        ),
        zorder=22,
    )
    ax.text(
        nx,
        ny + arrow_h + 0.010 * (ymax - ymin),
        "N",
        ha="center",
        va="bottom",
        fontsize=12,
        fontweight="bold",
        color="#111827",
        zorder=22,
    )

    # Title and subtitle
    fig.text(
        left_in / fig_w_in,
        0.982,
        "Predicted Deforestation Risk from Proposed Road Expansion in Rondônia, Brazil",
        ha="left",
        va="top",
        fontsize=16.5,
        fontweight="bold",
        color="#111827",
    )
    fig.text(
        left_in / fig_w_in,
        0.930,
        "Proposed BR-421 alignment and its 5.5 km risk buffer shown over existing roads, deforested areas and protected forest",
        ha="left",
        va="top",
        fontsize=9.8,
        color="#4b5563",
    )

    # ------------------------------------------------------------------
    # Right-hand information panel
    # ------------------------------------------------------------------
    info_left_in = left_in + map_w_in + 0.42
    info_width_in = fig_w_in - info_left_in - 0.30
    info_bottom_in = bottom_in
    info_height_in = map_h_in
    info = fig.add_axes(
        [
            info_left_in / fig_w_in,
            info_bottom_in / fig_h_in,
            info_width_in / fig_w_in,
            info_height_in / fig_h_in,
        ]
    )
    info.set_xlim(0, 1)
    info.set_ylim(0, 1)
    info.axis("off")

    # Panel background
    info.add_patch(
        mpatches.FancyBboxPatch(
            (0.0, 0.0), 1.0, 1.0,
            boxstyle="round,pad=0.012,rounding_size=0.025",
            facecolor="white", edgecolor="#e5e7eb", linewidth=1.0, zorder=0,
        )
    )

    def section(y, title):
        info.text(0.06, y, title, fontsize=12.5, fontweight="bold", color="#111827",
                  ha="left", va="top", zorder=5)
        info.plot([0.06, 0.94], [y - 0.032, y - 0.032], color="#e5e7eb", lw=1.0,
                  transform=info.transAxes, clip_on=False, zorder=5)

    # Legend
    section(0.965, "Legend")
    legend_y = 0.895
    step = 0.0435

    def legend_box(y, fc, ec="none", alpha=1.0, lw=1.0):
        info.add_patch(
            mpatches.Rectangle(
                (0.065, y - 0.019), 0.068, 0.031,
                facecolor=fc, edgecolor=ec, alpha=alpha, linewidth=lw, zorder=6,
            )
        )

    def legend_line(y, color, lw=2.6, casing=False):
        if casing:
            info.plot([0.056, 0.142], [y - 0.003, y - 0.003], color="white",
                      lw=lw + 2.0, solid_capstyle="round", zorder=6)
        info.plot([0.060, 0.138], [y - 0.003, y - 0.003], color=color,
                  lw=lw, solid_capstyle="round", zorder=7)

    legend_box(legend_y, "#2a9d5c")
    info.text(0.175, legend_y - 0.003, "Protected forest", fontsize=9.8, va="center", color="#1f2937", zorder=6)
    legend_y -= step

    legend_box(legend_y, "#d89b6a")
    info.text(0.175, legend_y - 0.003, "Deforested area", fontsize=9.8, va="center", color="#1f2937", zorder=6)
    legend_y -= step

    legend_line(legend_y, "#3c444f", lw=2.0)
    info.text(0.175, legend_y - 0.003, "Existing roads", fontsize=9.8, va="center", color="#1f2937", zorder=6)
    legend_y -= step

    legend_box(legend_y, "#ffa64d", alpha=0.45)
    info.text(0.175, legend_y - 0.003, "5.5 km buffer around planned road", fontsize=9.8, va="center", color="#1f2937", zorder=6)
    legend_y -= step

    legend_box(legend_y, "#d62828")
    info.text(0.175, legend_y - 0.003, "Predicted risky area", fontsize=9.8, va="center", color="#1f2937", zorder=6)
    legend_y -= step

    legend_line(legend_y, "#1d4ed8", lw=3.2, casing=True)
    info.text(0.175, legend_y - 0.003, "Planned road (BR-421)", fontsize=9.8, va="center", color="#1f2937", zorder=6)
    legend_y -= step

    legend_box(legend_y, "white", ec="#141820", lw=2.0)
    info.text(0.175, legend_y - 0.003, "Rondônia state boundary", fontsize=9.8, va="center", color="#1f2937", zorder=6)

    # Summary
    section(0.575, "Corridor summary")
    summary_y = 0.508
    summary_step = 0.042
    info.text(0.065, summary_y, "Proposed road: BR-421", fontsize=8.9, color="#1f2937", va="top", zorder=6)
    summary_y -= summary_step
    info.text(0.065, summary_y, f"Road length: {road_length_km:,.1f} km", fontsize=8.9, color="#1f2937", va="top", zorder=6)
    summary_y -= summary_step
    info.text(0.065, summary_y, f"5.5 km buffer within Rondônia: {buffer_area_km2:,.0f} km²",
              fontsize=8.9, color="#1f2937", va="top", zorder=6)
    summary_y -= summary_step
    info.text(0.065, summary_y, f"Protected/deforested overlap: {overlap_area_km2:,.0f} km²",
              fontsize=8.9, color="#4b5563", va="top", zorder=6)
    summary_y -= summary_step + 0.006
    info.text(0.065, summary_y, f"Predicted risky area: {risk_area_km2:,.0f} km²",
              fontsize=10.0, fontweight="bold", color="#b91c1c", va="top", zorder=6)

    # Method note
    section(0.270, "Method")
    method = (
        "5.5 km buffer around proposed BR-421 = high-risk corridor. "
        "Predicted risky area excludes protected forest and existing "
        "deforestation, clipped to Rondônia. Areas computed in an "
        "equal-area projection."
    )
    method_wrapped = "\n".join(textwrap.wrap(method, width=45))
    info.text(
        0.065, 0.205, method_wrapped,
        fontsize=8.2, color="#374151", va="top", ha="left",
        linespacing=1.35, zorder=6,
    )

    # Footer / notes
    info.plot([0.06, 0.94], [0.097, 0.097], color="#e5e7eb", lw=1.0, zorder=5)
    info.text(
        0.065, 0.080,
        "CRS: ESRI:102033 — South America Albers Equal Area Conic\n"
        "Data: PredictDeforestation layers (planned road, roads,\n"
        "deforestation, protected forest)\n"
        "Boundary: IBGE state outline (simplified)",
        fontsize=7.0, color="#6b7280", va="top", linespacing=1.35, zorder=6,
    )

    # Save
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=200, facecolor=fig.get_facecolor())
    plt.close(fig)

    print(f"Proposed road length: {road_length_km:,.1f} km")
    print(f"5.5 km buffer within state: {buffer_area_km2:,.1f} km2")
    print(f"Predicted risky area: {risk_area_km2:,.1f} km2")
    print(f"Saved map to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
