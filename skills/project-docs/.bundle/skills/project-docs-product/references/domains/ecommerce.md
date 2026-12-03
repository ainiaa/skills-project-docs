# 电商领域 PRD 规范

> 状态：已启用为 PRD 检查项
>
> 公开依据复核：2026-12-02

## 适用范围

商品、结算、订单、支付、买家配送或售后结果发生变化，或评审既有电商规则时，核对涉及的条款。口径以项目现行渠道规则、促销和售后政策、支付约定及交易记录为依据。

## 要确认的口径

| 主题 | 写清本次变化 |
|---|---|
| 商品规格与可售 | 哪些规格或选项独立计价、独立管理库存或受销售渠道限制，买家何时可下单。 |
| 优惠与费用 | 适用对象、门槛、计算基数、组合顺序及按行分摊。部分退货跨过优惠门槛时，说明是否重算优惠、如何处理运费。 |
| 结算与库存预留 | 买家确认交易的时点、可核对和纠正的信息。说明库存何时检查、预留和释放，缺货或付款失败后买家看到什么、商品何时恢复可售。 |
| 订单与支付 | 分开订单、支付、履约和售后状态。说明以什么事实判定付款成功，订单取消或关闭后收到付款结果时谁核实、是否继续发货及资金如何处理。 |
| 分包与配送 | 按订单行、数量和包裹核对承诺与费用。区分已发和未发部分还能否取消或售后。 |
| 退款、退货与换货 | 可退数量、退款金额、去向和终态。说明收货、质检、退款、返库和换货发运的顺序及例外。 |

## 走读重点

按受影响的环节选样。涉及退款时，用同一笔脱敏交易或明确假设的可复算样本核对订单行、优惠分摊、实付和退款，还涉及配送或返库时再核对应状态。口径有分歧时，选能区分结果的场景（如退货后低于满减门槛），由对应业务负责人确认。特定市场的披露、取消和退款义务另核适用规则。

## 参考依据

OECD 用于核对交易信息和确认环节，厂商文档用于比较各自的处理方式。项目结论根据实际口径确认。

- 商品与优惠。 [Shopify 添加规格](https://help.shopify.com/en/manual/products/variants/add-variants) · [编辑规格](https://help.shopify.com/en/manual/products/variants/edit-variants) · [优惠组合](https://help.shopify.com/en/manual/discounts/discount-combinations)
- 交易确认与库存。 [OECD 交易确认建议](https://legalinstruments.oecd.org/public/doc/336/336.en.pdf#page=10) · [Shopify 结账](https://help.shopify.com/en/manual/checkout-settings) · [Adobe Commerce 订单与预留](https://experienceleague.adobe.com/en/docs/commerce-admin/inventory/basics/order-status)
- 订单、支付和配送。 [Shopify 订单状态](https://help.shopify.com/en/manual/fulfillment/managing-orders/order-status) · [Stripe 支付生命周期](https://docs.stripe.com/payments/paymentintents/lifecycle) · [Shopify 拆分配送](https://help.shopify.com/en/manual/checkout-settings/split-shipping) · [Adobe Commerce 订单发运](https://experienceleague.adobe.com/en/docs/commerce-admin/inventory/orders/shipments)
- 售后。 [Shopify 退货与换货](https://help.shopify.com/en/manual/fulfillment/managing-orders/returns) · [Adobe Commerce 退款单](https://experienceleague.adobe.com/en/docs/commerce-admin/stores-sales/order-management/credit-memos/credit-memo-create) · [Stripe 退款](https://docs.stripe.com/refunds)
