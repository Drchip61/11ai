#!/bin/zsh

cd ..
git clone https://github.com/FunAudioLLM/SenseVoice.git   
git clone https://github.com/fishaudio/Bert-VITS2.git

cp YYAssistant_server/Modules_standalone/SenseVoice/* SenseVoice/
cd SenseVoice
conda create -n sensevoice python=3.10 -y
conda activate sensevoice
conda install ffmpeg -y
pip3 install torch torchvision torchaudio
pip3 install -r requirements.txt
pip3 install -r requirements_add.txt
pip install --upgrade torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
cd ..

cp YYAssistant_server/Modules_standalone/BertVITS2/* Bert-VITS2/
cd Bert-VITS2
conda create -n bertvits python=3.10 -y
conda activate bertvits
conda install ffmpeg -y
pip3 install torch torchvision torchaudio
pip3 install -r requirements.txt
pip3 install -r requirements_add.txt
pip install --upgrade torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
cd ..

conda create -n vllm python=3.10 -y
conda activate vllm
conda install gcc -y
pip3 install torch torchvision torchaudio
pip3 install -r YYAssistant_server/Modules_standalone/VLLM/requirements.txt
pip install --upgrade torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128

conda create -n database python=3.10 -y
conda activate database
pip3 install torch torchvision torchaudio
conda install faiss -y
pip3 install -r YYAssistant_server/Modules_standalone/VectorDatabase/requirements.txt
pip install --upgrade torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128

cd YYAssistant_server
conda create -n yyassistant python=3.10 -y
conda activate yyassistant
conda install ffmpeg -y
pip3 install -r requirements.txt