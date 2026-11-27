# 纯开源多尺度 AIDC 裁判合成基准矩阵（Zero Real Data · Zero Custom Python）

本目录包含 4 套完全基于公开参考架构（OCP ORv3 / NVIDIA GB300 参考架构 / GB 50174 / ASHRAE TC 9.9）构建的合成基准工程，用于验证 `texsys judge` 在不同规模与物理边界下的合法性判断与五维工程价值评价，全套工程**不包含任何真实客户数据，也不包含任何项目专属 Python 代码**：

| 基准工程                                                             |  规模  | 核心考察能力                                                           |
| :------------------------------------------------------------------- | :----: | :--------------------------------------------------------------------- |
| [s1-2mw-brownfield-hybrid](s1-2mw-brownfield-hybrid/README.md)       |  2 MW  | 存量改造立柱障碍、旋转门扇扫掠净空、圆管 BVH 碰撞、棕地承重            |
| [s2-10mw-liquid-superpod](s2-10mw-liquid-superpod/README.md)         | 10 MW  | 铜光互连悬崖、800VDC 配电、多环路加压水力、JEDEC 热点与防自报强派生    |
| [s3-40mw-multifloor-building](s3-40mw-multifloor-building/README.md) | 40 MW  | 多层跨层竖井、三维管综 BVH、复杂环网潮流短路与 8760h 动态能耗          |
| [s4-100mw-campus-phased](s4-100mw-campus-phased/README.md)           | 100 MW | 多栋园区级大规模计算、多气候区 WUE/PUE、演进弹性与设计院零代码私有插槽 |

## 一键验证

```bash
uv run --locked texsys judge examples/aidc-judge-benchmarks/s1-2mw-brownfield-hybrid --mode strict-derived
uv run --locked texsys judge examples/aidc-judge-benchmarks/s2-10mw-liquid-superpod --mode strict-derived
uv run --locked texsys judge examples/aidc-judge-benchmarks/s3-40mw-multifloor-building --mode strict-derived
uv run --locked texsys judge examples/aidc-judge-benchmarks/s4-100mw-campus-phased --mode strict-derived
```
