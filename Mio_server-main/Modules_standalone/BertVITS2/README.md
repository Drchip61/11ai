# fap

fap to-wav in_dir out_dir
fap resample in-dir out_dir
fap slice-audio in_dir out_dir
fap loudness-norm in_dir out_dir
fap transcribe --recursive in_dir
fap merge-lab --recursive in_dir out_file "{PATH}|spkname|lang|{TEXT}"

# preprocess

修改 config.yml，和模型训练对应的 config.json
python preprocess_text.py --yml_config config.yml
python bert_gen.py --yml_config config.yml
python train_ms.py --yml_config config.yml
