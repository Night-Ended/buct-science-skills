# 从两个原单位开始

在包目录用空的 work 子目录执行下例。内容为示意，不含真实观测。甲站的两格量纲不同但同值。乙、丙、丁用来区分单位限定的失效标记、同形真数和限值。

~~~sh
mkdir -p work/in
printf '%s\n' '{"case_id":"demo","input_files":["task.md","读数.csv","dictionary.json"],"output_contract":["case_id","status","clean","usable","trace","report","qc"]}' > work/in/case.json
printf '%s\n' '按站号与项目原文判重，同组全合格同值留首条。按字典分单位判码，界限另记。' > work/in/task.md
cat > work/in/读数.csv <<'EOF'
站号,项目,刊值,单位,出处
甲,距离,1,m,A3
甲,距离,100,cm,A4
乙,距离,99,m,A5
丙,距离,99,cm,A6
丁,距离,≤99,m,A7
EOF
cat > work/in/dictionary.json <<'EOF'
{"tables":[{"file":"读数.csv","columns":{"key":["站号"],"metric":"项目","value":"刊值","unit":"单位","ref":"出处"}}],"metrics":{"距离":{"target":"m","lower":"0","upper":"100","bounds":"[]","units":{"m":{"factor":"1","offset":"0","number_codes":{"99":"未报"}},"cm":{"factor":"0.01","offset":"0"}}}}}
EOF
python3 -B run.py --input work/in --output work/result --portable
python3 -B run.py --input work/in --output work/result --portable --verify
~~~

预期示意为保留甲站 1 m、丙站 0.99 m。甲站第二格是等值副本，乙站只记未报，丁站仅登记小于等于 99 m 的界限。查看 trace.jsonl 的原始键、值列与 code_scope。审查者可以把输入目录和 replay 复制到另一处，在新的空目录复算。
