# 发票 OCR 离线验收

批处理使用 `app.ai.invoice_ocr`。测试中的 50 条阿里云响应均为合成数据，只验证映射、拦截和评估程序。未使用客户票据，未测量线上准确率。这里检查票面字段，科目、付款、企业身份、查重及制单还需由业务流程核实。

## 准备和回放

由有权限的人员在仓库外保存已获授权的 OCR 响应与人工标注。样本应包含多种清晰度、同图多票、输入错误、相似但不同的票，另留一组独立盲测样本。请勿将原图、票面、响应和标签放进 Git、日志或 PR。

在 `backend` 目录执行 `uv run --no-sync python evaluate_invoice_ocr.py /本机私有路径/cases.json`。工具仅在本机读 JSON，既不上传文件，也不创建凭证。输出仅含序号、字段名与异常码。有误放行时退出码为 1，输入无效时为 2。

输入为 JSON 数组。以下是一条未识别出发票的反例。

```json
[{
  "pages": 1,
  "response": {"count": 0, "subMsgs": []},
  "expected_clear": false,
  "expected": {}
}]
```

- `pages` 为实际页数，无法确认时填 null。`response` 为解码后的阿里云混贴发票 Data。
- `expected_clear` 表示人工认为票面满足自动提取条件。为 true 时必须填写完整标准答案。字段为 `invoice_no`、`invoice_code`（20 位票号可缺省）、`issue_date`、`amount`、`tax_amount`、`total_amount`、`counterparty_name`、`seller_tax_id`、`buyer_name`、`buyer_tax_id`、`summary`。号码使用字符串保留前导零，金额以元为单位。完整正例见 `tests/unit/test_invoice_ocr.py`。
- 分票种统计 `field_mismatches`、漏票 `missed_invoice`、转人工 `review` 及误放行 `unsafe_clear`。任一关键错误误放行时停止对该类业务启用自动通过，修订规则并用盲测样本重新验收。

## 适用范围

首版仅接收 JPG、PNG 和可验证的单页 PDF 进行 OCR，限适配器白名单中的增值税发票。多票、枚举不符、页数不明、金额不符均会拦截。关键字段只采信 0 至 1 范围内的值概率，首版预设下限 0.98，尚待真实标注校准。字段标签概率 `keyProb` 不能替代字段值概率。提供方返回纯文本或缺少概率时转人工，即使金额和日期完整也不会自动通过。企业启用前需要用本地样本确认实际响应字段、票种与概率量纲。

适配 [阿里云混贴发票识别响应](https://help.aliyun.com/zh/ocr/developer-reference/api-ocr-api-2021-07-07-recognizemixedinvoices) 时，单独的 `prism_keyValueInfo` 数组按字段和值双重核对，整数百分制 `valueProb` 除以 100 后判断。多明细项目需人工核实用途。该结构的回归用例同样使用合成数据。
