# 设备资料的可用性是否取决于工程问题

[第 31 轮](../interchange/results.md)上架问题受限于缺少高度、质量或载荷。6,814 份开发设备声明中，初查有 783 份列出高速接口，188 份未形成上架合同。同一批端口的命名和规格组合比上架决策丰富。先测能否凭真实接口资料设计跨平面的链路预留。独立核查接口、角色、速率、数量、通道占用和拆分模式。保留没有端口资料或无法建模的设备。

## 样本与开封顺序

- 回放[原设备目录](../evidence/transfer-31/index.json)中的 18,109 份 NetBox 原始设备 YAML。含无接口、零 U、缺质量和前次未获签发的物件。机架和键盘文档不冒充网络端口产品。已有判定只参与对照。接口层对新任务未见，上架任务已经用过同批资料。按[接口定义](https://netboxlabs.com/docs/netbox/models/dcim/interface/)区分管理用途与物理接口。
- 新引入 [SONiC 硬件目录](https://github.com/sonic-net/sonic-buildimage/tree/2eae1fafaf7f55ac60918b6fdefafbb1fdd3b18b/device)，[整库下载](https://codeload.github.com/sonic-net/sonic-buildimage/tar.gz/2eae1fafaf7f55ac60918b6fdefafbb1fdd3b18b) 34,209,602 字节，内容为 `sha256:d9fab55f86c1c6459b1008c0abe54b1c36c492dd931d342aba56912a8f64cb4a`。索引有 439 个 port_config.ini、226 个 hwsku.json 和 179 个 platform.json。保留全部，文件可以服务多个配置。同一厂商、平台及配置目录合在一组，多个芯片分表、没有配套的平台表和无主表的附件也登记。仅解析仓内可追溯的文件链接。型号、资料组合、硬件平台和设备项目分列。虚拟平台声明、相近名称和文件夹不能证成独立实物或运行中的 AI 集群。
- 按归一化厂商目录或任一文件的相同字节做传递闭包，跨格式同样适用。凡含第 31 轮开发设备的分量全数算开发。其他分量按含有 SONiC 原件与否分两层，各层按行数降序、成员摘要打破平局，依次归入累计行数较少的首次或复验组。开封前只作来源清点、内容归组、机械分片和同版批跑。所有原件复制到无扩展名、无厂商名的收件组。每片最多 750 个完整组。逐组用[冻结的混合入口](../directory/composition.md)实跑，保留没有签发和未读的文件。未经确认的 YAML 与别名留在分母。
- 开发组确定公共观察量，冻结后依次打开两个留出组。若发生方法修订，原判不撤销，同版整批复跑。记录从原件到读入、材料充分、工程可解、品质可区分、独立验证、实际发行和模型作答各段的失败。新增覆盖须扣除旧任务已覆盖的产品。按来源、配置、名称、物理平台与决策类分别统计，保留公用工具、机器时间、逐件录入和未计人工工时。未取得设备实测、安装卡和光模块互认证据的事项留作未决。
- [端口拆分说明](https://github.com/sonic-net/SONiC/wiki/How-to-breakout-a-port)与[官方配置读取代码](https://github.com/sonic-net/sonic-buildimage/blob/2eae1fafaf7f55ac60918b6fdefafbb1fdd3b18b/src/sonic-config-engine/portconfig.py)用于解释数据。[NVIDIA 双平面参考拓扑](https://docs.nvidia.com/reference-architectures/nvl72-ai-factory/networking-physical-topologies)给出分平面容错的工程动因。研究限定在本端的逻辑端口、标称单向速率和给定维护故障集。不能从端口总和授予整机交换能力、链路介质兼容、端到端吞吐或生产可用性。
