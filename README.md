# AITOTAL — AI-powered Nasdaq 100 Closed-Loop Quant Backtesting System

基于大语言模型（LLM）的纳斯达克 100 情绪量化·隔夜走势预测·闭环对账验证系统。

---

## 🎯 这是什么？

每天自动做 2 件事：

1. **盘后预测**（美东 16:20）：抓取当日全球金融新闻 → 大模型打分情绪 → 预测明天开盘涨跌
2. **次日验证**（美东 09:40）：获取真实开盘价 → 比对昨天预测 → 标记正确/错误 → 自动更新胜率看板

所有操作基于**美东时间**，通过 `pytz` 自动适配夏令时/冬令时。

---

## 🏗️ 四大模块

| 模块 | 运行时间 (ET) | 功能 |
|------|:---:|------|
| 时区管理 | 全局 | `pytz.America/New_York` 锁定，所有时间戳自适应 EST/EDT |
| 盘后预测 | 16:15–16:30 | 抓新闻 → LLM 情感打分 → 预测隔夜方向 → 存 JSON |
| 次日验证 | 09:35–09:50 | 读预测 → 获取开盘价 → 对比方向 → 标记对错 → 刷新看板 |
| 对账单 | 验证后自动 | 计算累计胜率 → 生成 Markdown 可视化报告 |

---

## 🚀 快速开始

### 1. 安装依赖

```bash
cd D:\AITOTAL
pip install -r requirements.txt
```

### 2. 配置 API Key

```bash
copy .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY
```

默认使用 DeepSeek API。也兼容任何 OpenAI 格式的 API（硅基流动 / OpenAI / 本地模型）。

### 3. 试运行

```bash
# 模拟预测（不发请求，不存盘）
python -m aitotal.main --mode predict --dry-run

# 正式预测
python -m aitotal.main --mode predict

# 验证（需要有待验证的预测记录）
python -m aitotal.main --mode verify

# 生成看板
python -m aitotal.main --mode dashboard
```

### 4. 设置定时任务

```powershell
# 以管理员身份运行 PowerShell
.\setup_windows_task.ps1
```

这会创建两个基于**美东时间**的 Windows 定时任务（自动适配夏令时）。

---

## 📊 预测对账单

运行后自动生成 `【预测对账单】历史胜率统计.md`，包含：

- 当前历史总胜率
- 已验证预测总次数 / 正确 / 错误
- 每笔预测的详细对账明细表
- 胜率解读参考

---

## ⚙️ 环境变量

| 变量 | 必填 | 默认值 | 说明 |
|------|:--:|--------|------|
| `DEEPSEEK_API_KEY` | ✅ | — | DeepSeek API 密钥 |
| `DEEPSEEK_BASE_URL` | — | `https://api.deepseek.com` | API 地址 |
| `DEEPSEEK_MODEL` | — | `deepseek-chat` | 模型名 |
| `OPENAI_API_KEY` | — | — | 兼容：OpenAI 或其他接口的 Key |
| `NEWS_PROVIDER` | — | `baidu` | 新闻源（baidu/google） |
| `NEWS_MAX_ITEMS` | — | `120` | 送入 LLM 的最大新闻条数 |

---

## 📁 项目结构

```
AITOTAL/
├── aitotal/
│   ├── config.py              # 配置加载
│   ├── timezone_utils.py      # 模块1：美东时区锁定
│   ├── news_fetcher.py        # 多源新闻抓取
│   ├── llm_analyzer.py        # 模块2：LLM 情绪打分
│   ├── market_data.py         # yfinance 行情获取
│   ├── predictor.py           # 模块2：预测编排
│   ├── verifier.py            # 模块3：验证编排
│   ├── dashboard.py           # 模块4：对账单生成
│   └── main.py                # CLI 入口
├── data/                      # 运行时数据
├── logs/                      # 运行日志
├── .env.example
├── requirements.txt
├── setup_windows_task.ps1
└── README.md
```

---

## ⚠️ 免责声明

本系统仅基于 LLM 对公开新闻的情绪量化分析进行机械预测，**不构成任何投资建议**。历史胜率不预示未来表现。使用者须独立判断，盈亏自负。
