# 工程覆盖和回放索引

按签发记录复核。每一行先看来源单位。不同轮次会复用同一来源和试题，表格不作跨行合计。任务说明所列条件之外的整机与整站交付资格均为未决。原始数据、控制样本和计量明细见[汇总文件](summary.json)。

## 资料到可执行任务

出题数按至少有一道题的原始单位计算。关联工装以完整角色覆盖为准，单侧题只计入题数。题数含同一来源衍生的任务。决策类按当批工程可行域或该版定义去重，跨批可能重复。所有阶段详见各行原收据。复修是已知失效模式的同批重放。

|版|研究对象|分组|来源单位|可出题/全部|题数|决策类|
|---|---|---|---|---:|---:|---:|
|5|[键盘声明](../transfer-5/all.json)|K|设计|19/20|22|22|
|5|[AI 与高性能计算系统](../transfer-5/all.json)|A|系统|7/10|16|11|
|5|[数据中心方案](../transfer-5/all.json)|R|参考设计|7/10|14|11|
|6|[原生电路板](../transfer-6/index.json)|M|仓库|8/24|8|6|
|6|[原生电路板](../transfer-6/index.json)|N|仓库|7/23|7|6|
|6|[训练系统声明](../transfer-6/index.json)|V51|配置|48/92|96|34|
|6|[训练系统声明](../transfer-6/index.json)|V60|配置|70/121|140|31|
|6|[训练系统声明](../transfer-6/index.json)|V61|配置|102/163|204|34|
|7|[无登记资料](../transfer-7/measure.json)|blind|唯一原件|183/311|193|156|
|7|[无登记资料](../transfer-7/measure.json)|dev|唯一原件|44/72|46|46|
|8|[站点实物清单](../transfer-8/measure.json)|dev|站点|2/3|28|14|
|8|[站点实物清单](../transfer-8/measure.json)|reserve|站点|7/8|47|27|
|9|[工程公告](../transfer-9/measure.json)|dev|项目|7/7|7|6|
|9|[工程公告](../transfer-9/measure.json)|reserve|项目|9/13|9|8|
|10|[定位板工装](../transfer-10/account.json)|dev|型号|12/16|22|20|
|10|[定位板工装](../transfer-10/account.json)|first|型号|11/35|12|11|
|11|[平面切件视觉检测](../transfer-11/account.json)|dev|设计包|10/12|21|16|
|11|[平面切件视觉检测](../transfer-11/account.json)|first|设计包|3/10|9|7|
|12|[计量时序](../transfer-12/report/dev.json)|dev|文件|13/17|13|8|
|12|[计量时序](../transfer-12/report/first.json)|first|文件|0/17|0|0|
|13|[时序重读](../transfer-13/report/dev.json)|dev|来源组|5/8|28|21|
|13|[时序重读](../transfer-13/report/first.json)|first|来源组|0/6|0|0|
|14|[轴体单曲线](../transfer-14/report/dev-a.json)|dev|轴体资料组|58/64|86|82|
|14|[轴体单曲线](../transfer-14/report/first.json)|first|轴体资料组|104/128|153|142|
|14|[轴体共用选型](../transfer-14/report/joint-a.json)|dev|轴体资料组|28/64|28|28|
|14|[轴体共用选型](../transfer-14/report/joint-first.json)|first|轴体资料组|46/128|46|45|
|16|[备用电源](../transfer-16/measure-dev.json)|dev|登记|5/11|5|5|
|16|[备用电源](../transfer-16/measure-reserve.json)|reserve|登记|3/30|3|3|
|17|[分段设备表](../transfer-17/measure-dev.json)|dev|登记|14/41|14|13|
|17|[分段设备表](../transfer-17/measure-reserve.json)|reserve|登记|0/11|0|0|
|18|[混合工业资料](../transfer-18/r1-report.json)|r1|资料组|275/400|560|411|
|18|[混合工业资料](../transfer-18/first-report.json)|first|资料组|99/170|153|86|
|18|[公告重读](../transfer-18/paired-report.json)|paired|资料组|5/14|5|4|
|19|[新键盘声明](../transfer-19/unseen-first-study.json)|keyboard|资料组|75/90|75|69|
|19|[新算力声明](../transfer-19/unseen-first-study.json)|mlperf|资料组|55/308|110|42|
|21|[固件与几何联合检具](../transfer-21/indexed-dev/study.json)|dev|定义|898/1788|898|765|
|21|[固件与几何联合检具](../transfer-21/indexed-first/study.json)|first|定义|58/131|58|56|
|21|[固件与几何联合检具](../transfer-21/indexed-second/study.json)|second|定义|50/113|50|47|
|22|[全时段功率配置](../transfer-22/dev-observed/compiled/study.json)|dev|计量组|2/12|2|2|
|22|[全时段功率配置](../transfer-22/first-observed/compiled/study.json)|first|计量组|84/97|84|78|
|22|[全时段功率配置](../transfer-22/second-observed/compiled/study.json)|second|计量组|65/106|65|64|
|22|[全时段功率配置](../transfer-22/archived-observed/compiled/study.json)|archived|计量组|28/48|28|26|
|23|[网络布线约束](../transfer-23/joint-dev.json)|dev|手册|5/8|31|10|
|23|[网络布线约束](../transfer-23/joint-first.json)|first|手册|1/5|1|1|
|23|[网络布线约束](../transfer-23/joint-second.json)|second|手册|0/4|0|0|
|28|[双温余热利用](../transfer-28/controls-dev.json)|dev|登记行|92/170|92|82|
|28|[双温余热利用](../transfer-28/controls-first.json)|first|登记行|21/71|21|21|
|28|[双温余热利用](../transfer-28/controls-second.json)|second|登记行|37/82|37|37|
|29|[整组控制器排程](../transfer-29/study-dev-wiring.json)|dev|目录|41/50|45|30|
|29|[整组检具工位](../transfer-29/study-dev-fixture.json)|dev|目录|5/50|5|4|
|29|[整组控制器排程](../transfer-29/study-first-wiring.json)|first|目录|7/10|8|7|
|29|[整组检具工位](../transfer-29/study-first-fixture.json)|first|目录|2/10|2|2|
|29|[整组控制器排程](../transfer-29/study-second-wiring.json)|second|目录|4/11|4|4|
|29|[整组检具工位](../transfer-29/study-second-fixture.json)|second|目录|1/11|1|1|
|29|[整组控制器排程复修](../transfer-29/west/study-dev-wiring.json)|dev|目录|41/50|45|30|
|29|[整组检具工位复修](../transfer-29/west/study-dev-fixture.json)|dev|目录|5/50|5|4|
|29|[整组控制器排程复修](../transfer-29/west/study-first-wiring.json)|first|目录|7/10|8|7|
|29|[整组检具工位复修](../transfer-29/west/study-first-fixture.json)|first|目录|2/10|2|2|
|29|[整组控制器排程复修](../transfer-29/west/study-second-wiring.json)|second|目录|7/11|7|7|
|29|[整组检具工位复修](../transfer-29/west/study-second-fixture.json)|second|目录|4/11|4|4|
|31|[设备声明上架](../transfer-31/group-dev.json)|dev|声明|1142/6814|1142|14|
|31|[机架声明配载](../transfer-31/group-dev.json)|dev|声明|40/117|40|7|
|31|[键盘目录直连扩展](../transfer-31/group-dev.json)|dev|声明|120/130|120|17|
|31|[设备声明上架](../transfer-31/group-first.json)|first|声明|1510/6124|1510|18|
|31|[机架声明配载](../transfer-31/group-first.json)|first|声明|13/30|13|6|
|31|[键盘目录直连扩展](../transfer-31/group-first.json)|first|声明|33/43|33|5|
|31|[设备声明上架](../transfer-31/group-second.json)|second|声明|541/5171|541|13|
|31|[机架声明配载](../transfer-31/group-second.json)|second|声明|1/8|1|1|
|31|[键盘目录直连扩展](../transfer-31/group-second.json)|second|声明|29/40|29|11|
|32|[三视图排料](../transfer-32/sheets/dev.json)|开发|仓库|185/406|555|340|
|32|[三视图排料](../transfer-32/sheets/first.json)|首次|仓库|23/81|47|37|
|32|[三视图排料](../transfer-32/sheets/second.json)|复验|仓库|30/98|66|54|
|33|[冗余冷源](../transfer-33/resilient/dev.json)|开发|入口|23/53|25|16|
|33|[冗余冷源](../transfer-33/resilient/first.json)|首次|入口|0/9|0|0|
|33|[冗余冷源](../transfer-33/resilient/second.json)|复验|入口|0/5|0|0|
|34|[表格供电](../transfer-34/release/dualfeed/dev.json)|开发|入口|42/253|104|43|
|34|[表格供电](../transfer-34/release/dualfeed/first.json)|首次|入口|0/200|0|0|
|34|[表格供电](../transfer-34/release/dualfeed/second.json)|复验|入口|0/97|0|0|
|34|[表格换热](../transfer-34/release/central/dev.json)|开发|入口|33/253|54|43|
|34|[表格换热](../transfer-34/release/central/first.json)|首次|入口|0/200|0|0|
|34|[表格换热](../transfer-34/release/central/second.json)|复验|入口|0/97|0|0|
|34|[语句供电增量](../transfer-34/supplement/release/dualfeed/dev.json)|开发|入口|39/453|123|31|
|34|[语句供电增量](../transfer-34/supplement/release/dualfeed/second.json)|复验|入口|2/97|2|2|
|34|[语句换热增量](../transfer-34/supplement/release/central/dev.json)|开发|入口|26/453|80|23|
|34|[语句换热增量](../transfer-34/supplement/release/central/second.json)|复验|入口|2/97|2|2|
|35|[轮廓精排](../transfer-35/cuts/release/dev.json)|开发|仓库|144/264|276|212|
|35|[轮廓精排](../transfer-35/cuts/release/first.json)|首次|仓库|31/71|142|84|
|35|[轮廓精排](../transfer-35/cuts/release/second.json)|复验|仓库|14/31|15|13|
|37|[位置与矩阵](../transfer-37/release/dev.json)|开发|厂商和名称|13/287|13|13|
|37|[位置与矩阵](../transfer-37/release/first.json)|首次|厂商和名称|0/105|0|0|
|37|[位置与矩阵](../transfer-37/release/second.json)|复验|厂商和名称|1/32|2|1|
|37|[声明工装](../transfer-37/tiers/dev.json)|开发|厂商和名称|200/287|220|196|
|37|[声明工装](../transfer-37/tiers/first.json)|首次|厂商和名称|77/105|80|72|
|37|[声明工装](../transfer-37/tiers/second.json)|复验|厂商和名称|16/32|19|16|
|37|[关联工装](../transfer-37/tiers/dev.json)|开发|厂商和名称|13/287|15|15|
|37|[关联工装](../transfer-37/tiers/first.json)|首次|厂商和名称|0/105|0|0|
|37|[关联工装](../transfer-37/tiers/second.json)|复验|厂商和名称|1/32|2|1|
|38|[技术资料目录](../transfer-38/run/dev.json)|archives-publication|地址|98/550|630|215|
|38|[键盘目录](../transfer-38/run/dev.json)|guides-keyboard|材料组|396/428|1515|843|
|38|[键盘目录](../transfer-38/run/dev.json)|same-keyboard|材料组|8/19|17|15|
|38|[键盘目录](../transfer-38/run/first.json)|first-keyboard|材料组|10/15|21|19|
|38|[技术资料目录](../transfer-38/run/first.json)|first-publication|地址|1/19|3|3|
|38|[键盘目录](../transfer-38/run/second.json)|second-keyboard|材料组|18/60|33|29|
|38|[技术资料目录](../transfer-38/run/second.json)|second-publication|地址|2/26|6|6|
|39|[泵负荷与供电区联动](../transfer-39/release/dev.json)|开发|入口|61/550|136|66|
|40|[六项同时请求](../transfer-40/same/dev.json)|dev|材料组|439/997|1669|764|
|40|[六项同时请求](../transfer-40/same/first.json)|first|材料组|7/34|9|9|
|40|[六项同时请求](../transfer-40/same/second.json)|second|材料组|11/86|15|15|
|42|[专业合同合并发行](../transfer-42/dev.json)|dev|材料组|439/997|1230|764|
|42|[专业合同合并发行](../transfer-42/first.json)|first|材料组|7/34|9|9|
|42|[专业合同合并发行](../transfer-42/second.json)|second|材料组|11/86|15|15|
|43|[双网平面配线](../transfer-43/results/dev.json)|dev|设备定义|453/7058|453|130|
|43|[双网平面配线](../transfer-43/results/first.json)|first|设备定义|273/5759|273|82|
|43|[双网平面配线](../transfer-43/results/second.json)|second|设备定义|251/5758|251|103|
|44|[键盘与网络自动分派](../transfer-44/results/dev.json)|dev|材料组|3231/6193|3231|2415|
|44|[键盘与网络自动分派](../transfer-44/results/first.json)|first|材料组|66/778|66|34|
|44|[键盘与网络自动分派](../transfer-44/results/second.json)|second|材料组|73/777|73|45|
|45|[有对象和阶段的功率声明](../transfer-45/dev.json)|dev|地址|18/75|30|18|
|45|[有对象和阶段的功率声明](../transfer-45/first.json)|first|地址|0/38|0|0|
|45|[有对象和阶段的功率声明](../transfer-45/second.json)|second|地址|2/37|4|4|
|45|[既有运营商复核](../transfer-45/review-a.json)|review-a|地址|0/19|0|0|
|45|[既有运营商复核](../transfer-45/review-b.json)|review-b|地址|2/26|6|6|

## 留出迁移与复用

第 38 轮目录、第 40 轮深读和第 42 轮发行共用材料。第 41 轮重放已归档的动作，未增加模型运行。第 45 轮表中仅列新入口。保留旧入口后，同一地址有一道题就计一次。新旧判断的工程角色没有合并。

|资料|收到地址|独立文件|原有题地址|新入口有题地址|并集有题地址|并集有题文件|
|---|---:|---:|---:|---:|---:|---:|
|本轮|107/150|103|9|20|24/150|22/103|
|其中两批留出|48/75|46|1|2|2/75|2/46|
|旧地址复核|29/45|29|3|2|3/45|3/29|

## 重复输入及模型波动

[同一批签发任务](../transfer-30/stability.json)含 1,432 条合同，1,243 种可见输入和 1,198 个决策类。只计覆盖一次。各类不保证来自不同的实际产品。

[同题三次重测](../transfer-30/repeatability.json)各使用 50 道题。固定策略每次通过 7 道。三次得分有差异时，计数说明取哪一次。

|提交方式|三次合格数|均合格|至少一次合格|合格状态改变|均达下界|至少一次达下界|
|---|---|---:|---:|---:|---:|---:|
|直接设计|7 · 6 · 8|5|9|4|2|3|
|隔离程序|10 · 13 · 11|7|17|10|2|9|

## 不读题的合格率

[固定方案](../transfer-31/blind.json)取开发组覆盖最多原始声明的一个合法提交。先按可出题的声明计，再按各阶段相对历史新出现的决策类计。分母为零的格子用短横线。留出结果仅用于诊断。

|任务|组别|可执行声明|组内决策类|新增决策类|固定方案通过的声明|固定方案通过的新类|固定方案达到下界的新类|
|---|---|---:|---:|---:|---:|---:|---:|
|机架配载|dev|1182|14|14|1182/1182|14/14|1/14|
|机架配载|first|1523|22|10|1510/1523|4/10|1/10|
|机架配载|second|542|14|1|541/542|1/1|0/1|
|直接扩展|dev|120|17|17|120/120|17/17|1/17|
|直接扩展|first|33|5|0|33/33|—|—|
|直接扩展|second|29|11|0|29/29|—|—|

## 隔离运行

已核对 105 组，共 13,153 次不同运行。每道题的各列使用同一分母。两数分别给出合格和达到该版下界的数量。单数仅代表合格。空列用短横线。常量与旧版复用策略的输入权限见各批协议。

|版|执行收据|分组|题数|参考|空提交|常量或复用|直接答题|隔离程序|执行数|
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
|5|[harbor](../transfer-5/harbor/primary-reuse.json)|primary|331|331|0|271|—|—|993|
|5|[harbor](../transfer-5/harbor/diagnostics-reuse.json)|diagnostics|187|187|0|187|—|—|561|
|6|[harbor](../transfer-6/harbor/primary-paired.json)|primary|33|33|0|32|5|13|165|
|6|[harbor](../transfer-6/harbor/diagnostics-paired.json)|diagnostics|10|10|0|10|1|0|50|
|7|[harbor](../transfer-7/harbor/primary-paired.json)|primary|149|149|0|—|11|105|596|
|7|[harbor](../transfer-7/harbor/diagnostics-paired.json)|diagnostics|7|7|0|—|4|3|28|
|8|[harbor](../transfer-8/harbor/primary-paired.json)|primary|16|16|0|—|6|4|64|
|8|[harbor](../transfer-8/harbor/diagnostics-paired.json)|diagnostics|11|11|0|—|10|6|44|
|9|[harbor](../transfer-9/harbor/primary-paired.json)|primary|8|8|0|—|6|6|32|
|9|[merit](../transfer-9/merit/harbor.json)|delta|3|3 · 3|0 · 0|1 · 0|0 · 0|0 · 0|15|
|9|[merit](../transfer-9/merit/harbor.json)|dev|6|6 · 6|0 · 0|5 · 0|4 · 0|4 · 4|30|
|9|[merit](../transfer-9/merit/harbor.json)|first|8|8 · 8|0 · 0|8 · 0|6 · 0|6 · 3|40|
|10|[harbor](../transfer-10/harbor.json)|dev|20|20 · 20|0 · 0|5 · 0|0 · 0|7 · 5|100|
|10|[harbor](../transfer-10/harbor.json)|first|11|11 · 11|0 · 0|1 · 0|0 · 0|2 · 2|55|
|11|[harbor](../transfer-11/harbor.json)|dev|16|16 · 16|0 · 0|16 · 0|1 · 0|13 · 2|80|
|11|[harbor](../transfer-11/harbor.json)|first|7|7 · 7|0 · 0|5 · 0|1 · 0|5 · 2|35|
|12|[harbor](../transfer-12/harbor.json)|dev|8|8 · 8|0 · 0|8 · 1|3 · 0|2 · 1|40|
|12|[harbor](../transfer-12/harbor.json)|exact|8|8 · 8|0 · 0|8 · 1|3 · 0|1 · 0|40|
|12|[harbor](../transfer-12/harbor.json)|single|13|13 · 13|0 · 0|13 · 1|8 · 0|1 · 0|65|
|13|[harbor](../transfer-13/harbor.json)|dev|21|21 · 21|0 · 0|21 · 1|7 · 0|6 · 2|105|
|14|[harbor](../transfer-14/harbor.json)|common|45|45 · 45|0 · 0|43 · 0|12 · 0|41 · 39|225|
|14|[harbor](../transfer-14/harbor.json)|dev|82|82 · 82|0 · 0|82 · 0|23 · 0|82 · 75|410|
|14|[harbor](../transfer-14/harbor.json)|first|142|142 · 142|0 · 0|137 · 0|49 · 0|140 · 134|710|
|14|[harbor](../transfer-14/harbor.json)|joint|28|28 · 28|0 · 0|28 · 0|11 · 0|28 · 26|140|
|16|[harbor](../transfer-16/harbor.json)|dev|5|5 · 5|0 · 0|5 · 2|0 · 0|0 · 0|25|
|16|[harbor](../transfer-16/harbor.json)|reserve|3|3 · 3|0 · 0|3 · 2|0 · 0|1 · 1|15|
|17|[harbor](../transfer-17/harbor.json)|dev|13|13 · 13|0 · 0|13 · 6|0 · 0|6 · 4|65|
|18|[harbor](../transfer-18/harbor.json)|declaration-release-harbor-diagnostics|17|17|0|17|9|5|85|
|18|[harbor](../transfer-18/harbor.json)|declaration-release-harbor-primary|65|65|0|55|5|34|325|
|18|[harbor](../transfer-18/harbor.json)|notice-review-release-retained-primary|4|4 · 4|0 · 0|4 · 3|3 · 0|4 · 4|20|
|19|[older-a](../transfer-19/older-a/harbor.json)|declaration-release-harbor-diagnostics|17|17 · 3|0 · 0|17 · 0|9 · 0|5 · 3|85|
|19|[older-a](../transfer-19/older-a/harbor.json)|declaration-release-harbor-primary|65|65 · 65|0 · 0|55 · 22|5 · 0|34 · 12|325|
|19|[unseen-a](../transfer-19/unseen-a/harbor.json)|declaration-release-harbor-diagnostics|17|17 · 1|0 · 0|17 · 0|10 · 0|8 · 1|85|
|19|[unseen-a](../transfer-19/unseen-a/harbor.json)|declaration-release-harbor-primary|94|94 · 94|0 · 0|79 · 30|8 · 1|57 · 22|470|
|20|[audit-dev](../transfer-20/audit-dev/harbor.json)|dev-i51|2|2 · 2|0 · 0|2 · 1|0 · 0|1 · 1|10|
|20|[audit-dev](../transfer-20/audit-dev/harbor.json)|grid|21|21 · 21|0 · 0|21 · 1|4 · 0|9 · 4|105|
|20|[audit-first](../transfer-20/audit-first/harbor.json)|first-i30|40|40 · 40|0 · 0|24 · 1|22 · 0|23 · 9|200|
|20|[audit-first](../transfer-20/audit-first/harbor.json)|first-i31|30|30 · 30|0 · 0|14 · 0|18 · 0|22 · 14|150|
|20|[audit-first](../transfer-20/audit-first/harbor.json)|first-i41|3|3 · 3|0 · 0|2 · 0|2 · 0|2 · 1|15|
|20|[audit-first](../transfer-20/audit-first/harbor.json)|first-i50|1|1 · 1|0 · 0|1 · 0|0 · 0|1 · 1|5|
|20|[audit-first](../transfer-20/audit-first/harbor.json)|first-t50|1|1 · 1|0 · 0|1 · 0|0 · 0|0 · 0|5|
|20|[audit-second](../transfer-20/audit-second/harbor.json)|second-i20|16|16 · 16|0 · 0|12 · 4|10 · 0|7 · 3|80|
|20|[audit-second](../transfer-20/audit-second/harbor.json)|second-i21|31|31 · 31|0 · 0|19 · 2|19 · 0|15 · 9|155|
|20|[audit-second](../transfer-20/audit-second/harbor.json)|second-i40|16|16 · 16|0 · 0|8 · 3|6 · 0|12 · 5|80|
|21|[trial-first/audit](../transfer-21/trial-first/audit/harbor.json)|first|56|56 · 56|0 · 0|7 · 7|0 · 0|0 · 0|280|
|21|[trial-second/audit](../transfer-21/trial-second/audit/harbor.json)|second|47|47 · 47|0 · 0|4 · 4|0 · 0|0 · 0|235|
|22|[audit](../transfer-22/audit/harbor.json)|additional|5|5 · 5|0 · 0|2 · 1|2 · 0|4 · 2|25|
|22|[audit](../transfer-22/audit/harbor.json)|external|26|26 · 26|0 · 0|21 · 5|7 · 0|16 · 6|130|
|23|[trial-dev/audit](../transfer-23/trial-dev/audit/harbor.json)|dev|10|10 · 10|0 · 0|1 · 1|0 · 0|0 · 0|50|
|23|[validated-dev/audit](../transfer-23/validated-dev/audit/harbor.json)|dev|10|10 · 10|0 · 0|1 · 1|0 · 0|0 · 0|50|
|23|[validated-first/audit](../transfer-23/validated-first/audit/harbor.json)|first|1|1 · 1|0 · 0|0 · 0|0 · 0|0 · 0|5|
|28|[trial-dev/audit](../transfer-28/trial-dev/audit/harbor.json)|dev|82|82 · 82|0 · 0|37 · 18|17 · 3|2 · 1|410|
|28|[trial-first/audit](../transfer-28/trial-first/audit/harbor.json)|first|21|21 · 21|0 · 0|4 · 2|4 · 0|1 · 0|105|
|28|[trial-second/audit](../transfer-28/trial-second/audit/harbor.json)|second|37|37 · 37|0 · 0|8 · 0|5 · 1|2 · 0|185|
|29|[trial-dev-wiring/audit](../transfer-29/trial-dev-wiring/audit/harbor.json)|dev|30|30 · 30|0 · 0|1 · 1|8 · 2|25 · 9|150|
|29|[trial-dev-fixture/audit](../transfer-29/trial-dev-fixture/audit/harbor.json)|dev|4|4 · 4|0 · 0|2 · 1|0 · 0|0 · 0|20|
|29|[trial-first-wiring/audit](../transfer-29/trial-first-wiring/audit/harbor.json)|first|7|7 · 7|0 · 0|0 · 0|0 · 0|4 · 1|35|
|29|[trial-first-fixture/audit](../transfer-29/trial-first-fixture/audit/harbor.json)|first|2|2 · 2|0 · 0|0 · 0|0 · 0|0 · 0|10|
|29|[trial-second-wiring/audit](../transfer-29/trial-second-wiring/audit/harbor.json)|second|4|4 · 4|0 · 0|0 · 0|1 · 1|4 · 1|20|
|29|[trial-second-fixture/audit](../transfer-29/trial-second-fixture/audit/harbor.json)|second|1|1 · 1|0 · 0|0 · 0|0 · 0|0 · 0|5|
|29|[trial-dev-revised-wiring/audit](../transfer-29/trial-dev-revised-wiring/audit/harbor.json)|dev|30|30 · 30|0 · 0|1 · 1|6 · 1|20 · 8|150|
|29|[trial-second-revised-wiring/audit](../transfer-29/trial-second-revised-wiring/audit/harbor.json)|second|7|7 · 7|0 · 0|0 · 0|1 · 1|5 · 2|35|
|29|[trial-second-revised-fixture/audit](../transfer-29/trial-second-revised-fixture/audit/harbor.json)|second|4|4 · 4|0 · 0|0 · 0|0 · 0|0 · 0|20|
|30|[round-a/audit](../transfer-30/round-a/audit/harbor.json)|corridor|10|10 · 10|0 · 0|1 · 1|0 · 0|0 · 0|50|
|30|[round-a/audit](../transfer-30/round-a/audit/harbor.json)|heatreuse|10|10 · 10|0 · 0|2 · 0|1 · 1|0 · 0|50|
|30|[round-a/audit](../transfer-30/round-a/audit/harbor.json)|indexed-layout|10|10 · 10|0 · 0|1 · 1|0 · 0|0 · 0|50|
|30|[round-a/audit](../transfer-30/round-a/audit/harbor.json)|multiscan|10|10 · 10|0 · 0|0 · 0|3 · 2|6 · 2|50|
|30|[round-a/audit](../transfer-30/round-a/audit/harbor.json)|power-channels|10|10 · 10|0 · 0|3 · 0|3 · 0|4 · 2|50|
|30|[round-b/audit](../transfer-30/round-b/audit/harbor.json)|corridor|10|10 · 10|0 · 0|1 · 1|0 · 0|0 · 0|50|
|30|[round-b/audit](../transfer-30/round-b/audit/harbor.json)|heatreuse|10|10 · 10|0 · 0|2 · 0|1 · 1|1 · 0|50|
|30|[round-b/audit](../transfer-30/round-b/audit/harbor.json)|indexed-layout|10|10 · 10|0 · 0|1 · 1|0 · 0|0 · 0|50|
|30|[round-b/audit](../transfer-30/round-b/audit/harbor.json)|multiscan|10|10 · 10|0 · 0|0 · 0|2 · 1|5 · 2|50|
|30|[round-b/audit](../transfer-30/round-b/audit/harbor.json)|power-channels|10|10 · 10|0 · 0|3 · 0|3 · 0|7 · 4|50|
|30|[round-c/audit](../transfer-30/round-c/audit/harbor.json)|corridor|10|10 · 10|0 · 0|1 · 1|0 · 0|0 · 0|50|
|30|[round-c/audit](../transfer-30/round-c/audit/harbor.json)|heatreuse|10|10 · 10|0 · 0|2 · 0|1 · 1|0 · 0|50|
|30|[round-c/audit](../transfer-30/round-c/audit/harbor.json)|indexed-layout|10|10 · 10|0 · 0|1 · 1|0 · 0|0 · 0|50|
|30|[round-c/audit](../transfer-30/round-c/audit/harbor.json)|multiscan|10|10 · 10|0 · 0|0 · 0|3 · 2|6 · 2|50|
|30|[round-c/audit](../transfer-30/round-c/audit/harbor.json)|power-channels|10|10 · 10|0 · 0|3 · 0|4 · 0|5 · 2|50|
|31|[trial-dev-directbanks/audit](../transfer-31/trial-dev-directbanks/audit/harbor.json)|dev|17|17 · 17|0 · 0|8 · 1|4 · 0|1 · 0|85|
|31|[trial-dev-racksteps/audit](../transfer-31/trial-dev-racksteps/audit/harbor.json)|dev|14|14 · 14|0 · 0|1 · 1|5 · 0|1 · 1|70|
|31|[trial-first-directbanks/audit](../transfer-31/trial-first-directbanks/audit/harbor.json)|first|5|5 · 5|0 · 0|2 · 1|0 · 0|0 · 0|25|
|31|[trial-first-racksteps/audit](../transfer-31/trial-first-racksteps/audit/harbor.json)|first|22|22 · 22|0 · 0|1 · 1|8 · 0|1 · 0|110|
|31|[trial-second-directbanks/audit](../transfer-31/trial-second-directbanks/audit/harbor.json)|second|11|11 · 11|0 · 0|5 · 1|0 · 0|1 · 0|55|
|31|[trial-second-racksteps/audit](../transfer-31/trial-second-racksteps/audit/harbor.json)|second|14|14 · 14|0 · 0|1 · 1|7 · 0|2 · 1|70|
|32|[trial-dev/audit](../transfer-32/trial-dev/audit/harbor.json)|dev|32|32 · 32|0 · 0|7 · 0|15 · 2|8 · 7|160|
|32|[trial-first/audit](../transfer-32/trial-first/audit/harbor.json)|first|37|37 · 37|0 · 0|3 · 0|14 · 0|7 · 6|185|
|32|[trial-second/audit](../transfer-32/trial-second/audit/harbor.json)|second|54|54 · 54|0 · 0|5 · 0|11 · 0|12 · 11|270|
|33|[trial-dev/audit](../transfer-33/trial-dev/audit/harbor.json)|dev|16|16 · 16|0 · 0|4 · 3|2 · 0|1 · 0|80|
|34|[release/dualfeed/trial-dev/audit](../transfer-34/release/dualfeed/trial-dev/audit/harbor.json)|dev|43|43 · 43|0 · 0|12 · 2|15 · 0|8 · 3|215|
|34|[release/central/trial-dev/audit](../transfer-34/release/central/trial-dev/audit/harbor.json)|dev|43|43 · 43|0 · 0|12 · 6|0 · 0|3 · 0|215|
|34|[supplement/release/dualfeed/trial-dev/audit](../transfer-34/supplement/release/dualfeed/trial-dev/audit/harbor.json)|dev|31|31 · 31|0 · 0|9 · 1|13 · 0|4 · 1|155|
|34|[supplement/release/dualfeed/trial-second/audit](../transfer-34/supplement/release/dualfeed/trial-second/audit/harbor.json)|second|2|2 · 2|0 · 0|0 · 0|1 · 0|0 · 0|10|
|34|[supplement/release/central/trial-dev/audit](../transfer-34/supplement/release/central/trial-dev/audit/harbor.json)|dev|23|23 · 23|0 · 0|4 · 2|0 · 0|1 · 0|115|
|34|[supplement/release/central/trial-second/audit](../transfer-34/supplement/release/central/trial-second/audit/harbor.json)|second|2|2 · 2|0 · 0|0 · 0|0 · 0|0 · 0|10|
|35|[cuts/trial-dev/audit](../transfer-35/cuts/trial-dev/audit/harbor.json)|dev|32|32 · 32|0 · 0|19 · 0|0 · 0|25 · 25|160|
|35|[cuts/trial-first/audit](../transfer-35/cuts/trial-first/audit/harbor.json)|first|84|84 · 84|0 · 0|55 · 2|0 · 0|59 · 53|420|
|35|[cuts/trial-second/audit](../transfer-35/cuts/trial-second/audit/harbor.json)|second|13|13 · 13|0 · 0|9 · 0|1 · 0|8 · 8|65|
|37|[release/trial-dev/audit](../transfer-37/release/trial-dev/audit/harbor.json)|dev|13|13 · 13|0 · 0|1 · 1|0 · 0|0 · 0|65|
|37|[release/trial-second/audit](../transfer-37/release/trial-second/audit/harbor.json)|second|1|1 · 1|0 · 0|0 · 0|0 · 0|0 · 0|5|
|37|[tiers/declared/trial-dev/audit](../transfer-37/tiers/declared/trial-dev/audit/harbor.json)|dev|32|32 · 32|0 · 0|0 · 0|0 · 0|0 · 0|160|
|37|[tiers/declared/trial-first/audit](../transfer-37/tiers/declared/trial-first/audit/harbor.json)|first|72|72 · 72|0 · 0|0 · 0|0 · 0|0 · 0|360|
|37|[tiers/declared/trial-second/audit](../transfer-37/tiers/declared/trial-second/audit/harbor.json)|second|16|16 · 16|0 · 0|0 · 0|0 · 0|0 · 0|80|
|37|[tiers/paired/trial-dev/audit](../transfer-37/tiers/paired/trial-dev/audit/harbor.json)|dev|15|15 · 15|0 · 0|1 · 1|0 · 0|0 · 0|75|
|37|[tiers/paired/trial-second/audit](../transfer-37/tiers/paired/trial-second/audit/harbor.json)|second|1|1 · 1|0 · 0|0 · 0|0 · 0|0 · 0|5|
|39|[release/trial-dev/audit](../transfer-39/release/trial-dev/audit/harbor.json)|dev|66|66 · 66|0 · 0|10 · 1|16 · 1|3 · 0|330|
