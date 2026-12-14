# 실행 환경 스냅샷 (Jetson 초기화 전 기록)

기록일: 2026-12-14. 비전 Jetson의 `~/venvs/sayfe_vision` 가상환경에서 수집한 값입니다. 재현을 보장하지 않으며 참고용입니다.

```
# R36 (release), REVISION: 5.0, GCID: 43688277, BOARD: generic, EABI: aarch64, DATE: Fri Jan 16 03:50:45 UTC 2026
NVIDIA Jetson Orin Nano Engineering Reference Developer Kit Super
Python 3.10.12
```

## 주요 패키지

```
bleak==3.0.2
Flask==3.1.3
Jinja2==3.1.6
numpy==1.26.4
opencv-python==5.0.0.93
psutil==7.2.2
tensorrt==10.3.0
tensorrt_dispatch==10.3.0
tensorrt_lean==10.3.0
torch @ file:///home/user/torch-2.8.0-cp310-cp310-linux_aarch64.whl
torchvision @ file:///home/user/torchvision-0.23.0-cp310-cp310-linux_aarch64.whl
ultralytics==8.4.173
ultralytics-thop==2.2.2
Werkzeug==3.1.9
cv2 (import) 5.0.0
tensorrt (import) 10.3.0
torchaudio 2.8.0 (AudioDetection/.deps, 별도 설치)
```

## pip freeze 전체

```
absl-py==2.5.0
appdirs==1.4.4
apturl==0.5.2
async-timeout==5.0.1
attrs==21.2.0
bcrypt==3.2.0
beautifulsoup4==4.15.0
beniget==0.4.1
bleak==3.0.2
blinker==1.9.0
Brlapi==0.8.3
Brotli==1.0.9
certifi==2020.6.20
chardet==4.0.0
click==8.5.0
colorama==0.4.4
cpuset==1.6
cryptography==3.4.8
cuda-bindings==13.3.1
cuda-pathfinder==1.7.0
cuda-toolkit==13.0.3.0
cupshelpers==1.0
cycler==0.11.0
dbus-fast==5.0.26
dbus-python==1.2.18
decorator==4.4.2
defer==1.0.6
distro==1.7.0
distro-info==1.1+ubuntu0.2
duplicity==0.8.21
fasteners==0.14.1
filelock==4.0.12
Flask==3.1.3
fonttools==4.29.1
fs==2.4.12
fsspec==2026.9.0
future==0.18.2
gast==0.5.2
gdown==6.4.1
grpcio==1.84.0
httplib2==0.20.2
idna==3.3
importlib-metadata==4.6.4
itsdangerous==2.2.0
jeepney==0.7.1
jetson-stats==7.2.1
Jetson.GPIO==2.1.9
Jinja2==3.1.6
keyring==23.5.0
kiwisolver==1.3.2
language-selector==0.1
launchpadlib==1.10.16
lazr.restfulclient==0.14.4
lazr.uri==1.0.6
lockfile==0.12.2
louis==3.20.0
lxml==4.8.0
lz4==3.1.3+dfsg
macaroonbakery==1.3.1
Mako==1.1.3
Markdown==3.10.3
MarkupSafe==3.0.4
matplotlib==3.5.1
ml_dtypes==0.6.0
monotonic==1.6
more-itertools==8.10.0
mpmath==1.3.0
networkx==3.4.2
numpy==1.26.4
nvidia-cublas==13.1.1.3
nvidia-cuda-cupti==13.0.85
nvidia-cuda-nvrtc==13.0.88
nvidia-cuda-runtime==13.0.96
nvidia-cudnn-cu13==9.20.0.48
nvidia-cufft==12.0.0.61
nvidia-cufile==1.15.1.6
nvidia-curand==10.4.0.35
nvidia-cusolver==12.0.4.66
nvidia-cusparse==12.6.3.3
nvidia-cusparselt-cu13==0.8.1
nvidia-ml-py==13.610.43
nvidia-nccl-cu13==2.29.7
nvidia-nvjitlink==13.3.33
nvidia-nvshmem-cu13==3.4.5
nvidia-nvtx==13.0.85
oauthlib==3.2.0
olefile==0.46
onboard==1.4.1
onnx==1.23.1
opencv-python==5.0.0.93
packaging==21.3
pandas==1.3.5
paramiko==2.9.3
pexpect==4.8.0
Pillow==9.0.1
ply==3.11
polars==1.44.2
polars-runtime-32==1.44.2
protobuf==7.36.2
psutil==7.2.2
ptyprocess==0.7.0
pycairo==1.20.1
pycups==2.0.1
PyGObject==3.42.1
PyJWT==2.3.0
pymacaroons==0.13.0
PyNaCl==1.5.0
PyOpenGL==3.1.5
pyparsing==2.4.7
pyRFC3339==1.1
PySocks==1.7.1
python-apt==2.4.0+ubuntu4.1
python-dateutil==2.8.1
python-dbusmock==0.27.5
python-debian==0.1.43+ubuntu1.1
pythran==0.10.0
pytz==2022.1
pyxdg==0.27
PyYAML==5.4.1
requests==2.25.1
scipy==1.8.0
SecretStorage==3.3.1
six==1.16.0
smbus2==0.6.1
soupsieve==2.10
sympy==1.14.0
systemd-python==234
tensorboard==2.21.0
tensorboard-data-server==0.7.2
tensorrt==10.3.0
tensorrt_dispatch==10.3.0
tensorrt_lean==10.3.0
torch @ file:///home/user/torch-2.8.0-cp310-cp310-linux_aarch64.whl
torchvision @ file:///home/user/torchvision-0.23.0-cp310-cp310-linux_aarch64.whl
tqdm==4.70.1
triton==3.7.1
typing_extensions==4.16.0
ubuntu-advantage-tools==8001
ubuntu-drivers-common==0.0.0
ufoLib2==0.13.1
ultralytics==8.4.173
ultralytics-thop==2.2.2
unicodedata2==14.0.0
urllib3==1.26.5
urwid==2.1.2
wadllib==1.3.6
Werkzeug==3.1.9
xdg==5
xkit==0.0.0
zipp==1.0.0
```
