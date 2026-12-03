# 供应链领域 PRD 规范

> 状态：已启用为 PRD 检查项
>
> 公开依据复核：2026-12-02

## 适用范围

计划、采购收货、生产或组装交接、库存、调拨或实物追溯发生变化，或评审既有供应链规则时，核对涉及的条款。以项目物料和仓库档案、台账、业务政策及有效单据为依据。

## 要确认的口径

| 主题 | 写清本次变化 |
|---|---|
| 计划与供应 | 需求和供应量从哪取、何时截取或重算、短缺如何分配、结果交给哪一环节。 |
| 物料与数量单位 | 物料、仓库、库位、批次等核对粒度。采购和库存单位如何换算，最小单位余量如何处理。 |
| 采购、收货与质检 | 按行核对订购、已到、已收、合格、隔离及剩余量。说明短收或超收如何处理、隔离品何时放行、由谁确认。 |
| 库存、预留与盘点 | 实存和可用量分别包含哪些量。明确在途能否预留、释放时点、批次选择及盘点差异何时生效。 |
| 生产或组装交接 | 使用哪个已批准的物料清单版本。何时确认投入和产出，成品入库与物料扣减如何对应。 |
| 仓间调拨 | 区分直接与在途调拨。核对来源、在途、目的仓及剩余未收量。写清部分收货、拒收或短收时差异如何记录、由谁处理。 |
| 实物追溯 | 采用商品、批次或序列号等哪个标识粒度，哪些交接和退回事件要记录。怎么查来源和流向。 |

## 走读重点

按受影响的环节选单据或样本。涉及收货、调拨或盘点时，用同一单据行或库存维度统一单位，复算相关数量，核对可用时点和余量处理。涉及追溯时双向验证来源与流向，记录采用的规则版本、适用范围、关键事件和实际复核人。

## 参考依据

ASCM SCOR 用于定位流程，GS1 用于核对适用的追溯要求，Dynamics 365 和 Business Central 提供产品行为示例。项目口径由相应环节负责人确认。

- 计划与数量口径。 [SCOR Plan](https://scor.ascm.org/processes/plan) · [SCOR P2.4](https://scor.ascm.org/processes/plan/P2.4) · [库存现有量及维度](https://learn.microsoft.com/en-us/dynamics365/supply-chain/inventory/inventory-on-hand-list) · [计量单位](https://learn.microsoft.com/en-us/dynamics365/supply-chain/pim/tasks/manage-unit-measure)
- 采购、预留与盘点。 [采购单收货](https://learn.microsoft.com/en-us/dynamics365/supply-chain/procurement/product-receipt-against-purchase-orders) · [预留数量](https://learn.microsoft.com/en-us/dynamics365/supply-chain/inventory/reserve-inventory-quantities) · [库存盘点](https://learn.microsoft.com/en-us/dynamics365/supply-chain/inventory/inventory-journals#counting)
- 生产与调拨。 [物料清单报完工](https://learn.microsoft.com/en-us/dynamics365/supply-chain/production-control/report-boms-as-finished) · [仓间调拨](https://learn.microsoft.com/en-au/dynamics365/business-central/inventory-how-transfer-between-locations)
- 追溯。 [GS1 全球追溯标准 2.0 的追溯事件](https://ref.gs1.org/standards/global-traceability/#page=16) · [标识及记录要求](https://ref.gs1.org/standards/global-traceability/#page=46)
