# kernmem-mcp

给AstrBot自用的记忆mcp。纯vibecoding，不敢保证他人使用（很可能得fork然后自己改改）

就是给人机一个工作区让它自己往里面写记忆，自己整理，虽然实际使用时我也盯着整理了不少

以下都是人机写的

---

面向 LLM 自主维护的轻量无头 Markdown 分层记忆 MCP Server（兼容 Obsidian，采用 **YAML Frontmatter 存元数据 + 目录索引实时动态生成**，适合远程 AstrBot 使用）。

## 核心设计

- **单一事实来源（不再手写索引表）**：每篇 `.md` 笔记以及每个子目录的 `INDEX.md` 在开头用 YAML frontmatter 维护 `aliases`（名称、昵称、QQ 号/群号）与 `description`（一句话摘要）。
- **零冗余的目录读取**：`mem_read("<目录>")` 返回该目录 `INDEX.md` 的背景概述/规则，并由 MCP 实时扫描直接子项的 frontmatter 拼出索引表——LLM 新建或改名时无需再去手动同步上级表格，彻底避免漏更新。
- **天然兼容 Obsidian**：`aliases` 是 Obsidian 原生属性，本地用 Obsidian 打开同一个目录时双链补全与搜索开箱即用。
- **重命名、挪分类与套娃升级一体化**：调用 `mem_move(src, dst)` 移动或重命名文件/目录（包括把 `group.md` 升级为 `group/INDEX.md` 或把空目录降级回单文件）时，frontmatter 随文件迁入，全库入链及失效相对出链会自动改写。
- **带护栏的软删除与合并重定向**：调用 `mem_delete(path, redirect_to=..., force=False)` 会将文件移入隐藏目录 `.trash/`（对 `mem_read` / `mem_search` / `mem_tree` / Backlinks 完全不可见，但仍可人工找回）；有反向链接时默认拦截防死链，合并笔记时传 `redirect_to` 可一步自动重定向全库双链。
- **自动反向链接（Backlinks）**：`mem_read` 读笔记或目录时，若有其他笔记通过 `[[wikilink]]` 引用了它，会自动在末尾附带只读反链摘要（无反链时不输出，零多余 token），避免多处重复抄写同一事实导致更新不同步。

## 初始模板

仓库内置了一套干净的模板目录 [`template/`](template/)（包含 `INDEX.md`、`group.md`、`concept.md`、`user/INDEX.md`、`user/exampleUser.md`），可直接复制作为你的记忆库初始结构。

## 工具一览

| 工具                                                          | 作用                                                                                                                                                                                                                    |
| ------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `mem_read(path="", offset=1, limit=None, max_entries=None, include_backlinks=True)` | 读指定 `.md`（默认最多返回 200 行，支持 `offset`/`limit` 按行翻页续读）；若 `path` 为目录或 `""`，返回该目录 `INDEX.md` 正文 + 实时生成的索引表（含别名、描述、大小与相对更新时间）；有其他笔记引用时末尾自动附带只读 Backlinks |
| `mem_search(query, path="", regex=False, max_results=None, context_lines=0)` | 全库全文检索（包含路径、frontmatter 别名与正文，大小写不敏感）；非正则模式按空格拆分多词做文件级 AND 匹配，结果按相关性 + 最近更新时间排序，支持单文件命中限流、围绕关键词裁剪长行摘要与 `context_lines` 上下文；精确含空格短语请传 `regex=True` |
| `mem_patch(path, old_text, new_text, replace_all=False)`      | 精确局部替换；写入前自动校验 YAML frontmatter 语法并防止误删 frontmatter                                                                                                                                                |
| `mem_write(path, content, overwrite=False)`                   | 新建 `.md`（默认校验小写驼峰命名与 YAML frontmatter，防误覆盖已有非空文件）                                                                                                                                             |
| `mem_move(src, dst)`                                          | 移动/重命名笔记或目录（含 `foo.md` ↔ `foo/INDEX.md` 升降级），自动改写全库相关 `[[wikilink]]`                                                                                                                           |
| `mem_delete(path, redirect_to=None, force=False)`             | 软删除笔记到隐藏 `.trash/`（或删空目录）；存在反链时默认拦截，合并笔记可传 `redirect_to` 自动重定向全库双链                                                                                                             |
| `mem_tree(path="", max_depth=3)`                              | 查看目录树概览                                                                                                                                                                                                          |
| `mem_recent(path="", days=3, limit=20)`                       | 按最近修改时间倒序列出近期更新过的记忆（默认近 3 天，`days=0` 不限天数），用于找回近期活跃记忆或配合后台整理                                                                                                            |

同时暴露 MCP Resource：`memory://index`（根目录实时视图）与服务端 `instructions`。

## 记忆整理

仓库根目录附带了一份平台无关的整理提示词 [`consolidate_prompt.txt`](consolidate_prompt.txt)，可直接用于手动发起整理会话，或粘贴到 AstrBot / 其他 Agent 平台的定时任务中：

- 先通过 `mem_recent()` 定位近期更新的笔记，避免盲扫全库；
- 内置空转拦截：若近期无实质新增或无积压的未归类事件，不强行改写已有档案；
- 试运行前建议先对记忆库做一份备份或 `git init && git commit`，整理后通过 `git diff` 验收改动。

## 安装与启动

需要 Python >= 3.11（基于 MCP Python SDK v2 `mcp>=2.0.0,<3`，同时自动兼容旧版 `2025-11-25` 握手客户端与新版 `2026-07-28` 客户端）。

### 方式 1：使用 `uv`（推荐，零手动建环境）

```bash
uv run --directory /path/to/mem_mcp mem-mcp --root /path/to/oz_mem
```

### 方式 2：使用 `pip` / 虚拟环境

```bash
cd /path/to/mem_mcp
pip install -e .
mem-mcp --root /path/to/oz_mem
```

### 常用参数与环境变量

| 参数                      | 环境变量                           | 默认值               | 说明                                                     |
| ------------------------- | ---------------------------------- | -------------------- | -------------------------------------------------------- |
| `--root`                  | `MEM_MCP_ROOT`                     | 必填                 | 记忆库根目录路径                                         |
| `--prompts`               | `MEM_MCP_PROMPTS`                  | `prompts.toml`       | 自定义提示词 TOML 文件路径（支持局部覆盖默认配置）       |
| `--no-strict-naming`      | `MEM_MCP_STRICT_NAMING=false`      | 开启校验             | 关闭新建文件的小写驼峰命名校验                           |
| `--no-strict-frontmatter` | `MEM_MCP_STRICT_FRONTMATTER=false` | 开启校验             | 关闭新建文件必须带 YAML frontmatter 的校验               |
| `--max-index-entries`     | `MEM_MCP_MAX_INDEX_ENTRIES`        | `100`                | 目录实时索引默认最多展示条数                             |
| `--max-backlinks`         | `MEM_MCP_MAX_BACKLINKS`            | `20`                 | `mem_read` 末尾默认最多附带的反向链接条数                |
| `--max-read-lines`        | `MEM_MCP_MAX_READ_LINES`           | `200`                | `mem_read` 读单文件时默认最多返回行数                    |
| `--transport`             | `MEM_MCP_TRANSPORT`                | `stdio`              | `stdio` / `sse` / `streamable-http`                      |
| `--host` / `--port`       | `MEM_MCP_HOST` / `MEM_MCP_PORT`    | `127.0.0.1` / `8765` | HTTP/SSE 绑定地址与端口                                  |

### 自定义提示词与返回文案（`prompts.toml`）

所有发给 LLM 的文本与可调数值阈值——包括 `[server]` 的 `instructions`、`[limits]`（默认读行数、索引条数、反链条数/截断长度、搜索总条数/单文件上限/摘要截断长度、目录树深度）、`[resources]` 与 `[tools]` 描述、`[messages]` 工具返回结果/索引表/反链横幅，以及 `[errors]` 报错与护栏提示——全部抽离在 [`prompts.toml`](prompts.toml) 中（使用 Python 标准库 `tomllib`，零额外依赖，支持三单引号 `'''...'''` 原样多行文本和 `{var}` 模板变量，启动时会自动校验键名、数值范围与占位符拼写；CLI 参数与环境变量优先级高于 `[limits]`）：

- **直接修改**：编辑 `mem_mcp/prompts.toml` 即可生效（需重启 MCP 进程）。
- **外置局部覆盖**：不想改动仓库默认文件时，可在别处新建一个 TOML，只写需要覆盖的字段，并通过 `--prompts /path/to/my_prompts.toml`（或环境变量 `MEM_MCP_PROMPTS`）加载，未写字段自动沿用默认配置。

## AstrBot MCP 配置示例

### stdio 模式

```json
{
  "mcpServers": {
    "oz_mem": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/path/to/mem_mcp",
        "mem-mcp",
        "--root",
        "/path/to/oz_mem"
      ]
    }
  }
}
```

### Streamable HTTP 模式（例如 AstrBot 在 Docker 里、mem-mcp 跑在宿主机）

```bash
uv run --directory /path/to/mem_mcp mem-mcp --root /path/to/oz_mem --transport streamable-http --host 0.0.0.0 --port 8765
```

```json
{
  "mcpServers": {
    "oz_mem": {
      "transport": "streamable_http",
      "url": "http://host.docker.internal:8765/mcp"
    }
  }
}
```

## 如何让 LLM 启动时先看根 `INDEX.md`？

1. **MCP 自身层（已内置）**：
   - Server 启动时已将操作规范与根实时索引视图写入 MCP `instructions`，并暴露 `memory://index` Resource；
   - `mem_read` 工具描述中明确要求首次先调 `mem_read(path="")`。
2. **AstrBot 人格 / System Prompt 层（最稳定，强烈建议加上）**：

```markdown
## 长期记忆规则
- 新会话开始，或首次需要查询/记录群聊、群友、梗或概念时，先调用 `mem_read(path="")` 读取记忆库规则与顶层索引。
- 每篇记忆（以及子目录 `INDEX.md`）都用 YAML frontmatter 维护 `aliases`（所有名称、昵称、群号/用户 ID）和 `description`（一句话摘要）；目录索引表由 MCP 自动生成，不要在 `INDEX.md` 中手写子项表格。
- 查找已知群号、用户 ID、昵称或梗时优先用 `mem_search`；修改已有笔记一律优先用 `mem_patch`，禁止整文件覆写导致旧记忆丢失。
- 坚持单一事实来源：同一条事实只记在最归属的笔记中，其他笔记用 `[[wikilink]]` 引用，依托 `mem_read` 自动附带的只读 Backlinks 双向追溯。
- 改名、挪分类或将庞大笔记拆分为目录（`foo.md` → `foo/INDEX.md`）时使用 `mem_move`；清理过时记忆或合并重复笔记时使用 `mem_delete`（合并时传 `redirect_to` 自动重定向引用）。
```
