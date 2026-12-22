# 端口资料的批量设计入口

[结果与误放对照](results.md) · [样本登记](protocol.md) · [工程假设](contract.md)

在 Studio 的仓库根目录运行。标准目录是分片目录、对象目录、原件三层。同一对象目录只放描述该配置的原件。一个模板一组，或者一组放固定表、硬件配置及平台定义。无需改扩展名、填写端口参数或指定厂商。只接受普通文件。若来源明确还有失联的附件，传入 `--missing` 指定的 JSON 字符串列表，逐项给出 `分片目录名/对象目录名`，构建与验算使用同一列表。

## 一批自己的资料

先取得[固定版本的 SONiC 读表代码](https://raw.githubusercontent.com/sonic-net/sonic-buildimage/2eae1fafaf7f55ac60918b6fdefafbb1fdd3b18b/src/sonic-config-engine/portconfig.py)。此文件在工程输入目录之外，程序先验证 SHA-256。之后可离线运行。YAML 的复核还使用 Bun，冻结记录包含其版本及文件摘要。

```bash
export PYTHONDONTWRITEBYTECODE=1 HARBOR_DISABLE_TELEMETRY=1 HARBOR_ALLOW_TELEMETRY=0 LITELLM_LOCAL_MODEL_COST_MAP=true
study=tools/environment_factory/fabrics
deps=tools/environment_factory/collection
work=$(mktemp -d)
reader="$work/upstream.py.txt"
curl -fsSL 'https://raw.githubusercontent.com/sonic-net/sonic-buildimage/2eae1fafaf7f55ac60918b6fdefafbb1fdd3b18b/src/sonic-config-engine/portconfig.py' -o "$reader"
echo "81fdea19ebc5372d05fdcd32a5aceabc8fce2e7b3659aa0db8e342a1797e9e3f  $reader" | shasum -a 256 -c -
function texsys_reserve_ports() {
  uv run --locked --project "$deps" python -B -I "$study/ports.py" "$@"
}
engine=$(texsys_reserve_ports freeze)
token=$(texsys_reserve_ports build "$work/release" --engine "$engine" --reader "$reader" --raw originals)
texsys_reserve_ports verify "$work/release" --raw originals --expect "$token"
```

在 `data/links.json` 查对象对应任务、原件摘要和不签发原因。`data/observations.json` 以原件组摘要为键，列出规格、数量和端口名称。用 `--raw` 多次指定不同名称的分片。保留外置的 `token`。不要从待验目录中自行选用一个摘要。追加资料后使用新目录，增加 `--reuse "$work/release" --prior "$token"`。

原件组若有两组单个 10 Gb/s 接口与 64 组单个 400 Gb/s 接口，规格为 `[[[10],2],[[400],64]]`。以下候选把四个 400 Gb/s 接口均分给两侧。若一侧只分到一个，尽管正常容量足够，故障后会失去该侧全部容量。对象名需换成刚才签发的实际目录键。

```bash
printf '%s\n' '{"plan":[0,0,2,2]}' > "$work/candidate.json"
texsys_reserve_ports score "$work/release" originals/对象目录名 "$work/candidate.json" --raw originals --expect "$token"
texsys_reserve_ports pack "$work/release" "$work/packages" --raw originals --expect "$token"
```

只有合格设计生成 `deliverable.planes` 具名表。合格、违规、解析错误、缺交的退出码分别为 0、1、2、3。打包时每决策类抽取一个代表。扩展同类问题可以复用[目录处理、增量失效及发行器](../../../tools/environment_factory/scoped/catalogue.py)，保留专业的取证和裁判。

## 原试验与低成本回归

- [来源及分片](inventory_ports.py)需要同级 `panel31` 的原件与[原上架登记](../interchange/protocol.md)。将锁定的 SONiC 归档放在新目录 `planes43/hardware-ports.tar.gz`。下文脚本都以 `uv run --locked --project "$deps" python -B -I` 启动。预案及原版本摘要见[登记](../evidence/transfer-43/method.json)。复制同一资料时采用原始快照，采集时间及其他计时另记。
- 先运行 `inventory_ports.py planes43`，再以其回执运行 `inventory_ports.py planes43 --input 回执`。该命令适用于测量新的旧版运行时间。若目标是复现已登记结果，请在清点原件后直接从 `benchmarks/transfer/evidence/transfer-43/` 复制 `original.json` 与 `original/` 到新建的 `planes43/`，跳过新的旧版计时。将 `transfer-31/` 对应的 `group-{dev,first,second}.json` 放在同级 `panel31/`。原始试验的全流程需要原运行产生的基线回执，含时间的回执不能由异机新计时替代。核对旧记录可直接调用[只读统计](../reporting/planes.py)的 `report(trials.Evidence())`。原件到新任务可以直接采用上面的通用 CLI，逐个指定 `planes43/originals/` 下的同阶段目录。
- 在保留原基线回执的工作目录中，按 `reserve.py planes43 freeze`、`reserve.py planes43 dev --method 方法摘要` 顺序操作。首次、复验阶段改为 `first`、`second`，增加 `--previous 前阶段回执`。`marginal.py planes43 阶段 --report 该阶段回执` 比对增量与冷建。原可执行包为 `texsys-harbor-v43-planes-阶段.tar.gz`，完整性摘要在[分阶段回执](../evidence/transfer-43/packages/)。
- 日常修复只跑相应的反例。以下两条命令分别复验关联失效和缺少附件时的缓存隔离，无需下载整库或运行模型。

```bash
uv run --locked --project "$deps" python -B -I -m pytest -q "$study/test_fiber_input.py" -k internal_index
uv run --locked --project "$deps" python -B -I -m pytest -q "$study/test_ports.py" -k missing_cannot
```

对照[最早读取器](history/orig43code.patch)或[关联修复前](history/prebridge43.patch)时，将当前的 `sonic_tables.py` 复制到临时目录，在临时副本上反向应用对应补丁。原始工具、已记录结论与正式工作树保持不变。
