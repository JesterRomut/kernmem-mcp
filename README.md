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
- **套娃升级无缝衔接**：调用 `mem_promote("group.md")` 将单文件升级为 `group/INDEX.md` 时，其 frontmatter 随文件一起迁入，上级动态索引自动从 `[[group]]` 变为 `[[group/INDEX]]`，同时自动改写全库正文中的双链。
- **自动反向链接（Backlinks）**：`mem_read` 读笔记或目录时，若有其他笔记通过 `[[wikilink]]` 引用了它，会自动在末尾附带只读反链摘要（无反链时不输出，零多余 token），避免多处重复抄写同一事实导致更新不同步。

## 初始模板

仓库内置了一套干净的模板目录 [`template/`](template/)（包含 `INDEX.md`、`group.md`、`concept.md`、`user/INDEX.md`、`user/exampleUser.md`），可直接复制作为你的记忆库初始结构。

## 工具一览

| 工具                                                          | 作用                                                                                                                                                                                                                    |
| ------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `mem_read(path="", max_entries=None, include_backlinks=True)` | 读指定 `.md`；若 `path` 为目录或 `""`，返回该目录 `INDEX.md` 正文 + 由子项 frontmatter 实时生成的索引表（如需读 `INDEX.md` 原始 YAML 以便修改，直接传 `"<目录>/INDEX.md"`）；有其他笔记引用时末尾自动附带只读 Backlinks |
| `mem_search(query, path="", regex=False, max_results=30)`     | 全库全文检索（包含 frontmatter 的别名/ID 与正文，大小写不敏感）                                                                                                                                                         |
| `mem_patch(path, old_text, new_text, replace_all=False)`      | 精确局部替换；写入前自动校验 YAML frontmatter 语法并防止误删 frontmatter                                                                                                                                                |
| `mem_write(path, content, overwrite=False)`                   | 新建 `.md`（默认校验小写驼峰命名与 YAML frontmatter，防误覆盖已有非空文件）                                                                                                                                             |
| `mem_promote(path)`                                           | 将 `foo.md` 升级为 `foo/INDEX.md`（保留 frontmatter），并自动改写全库指向它的 `[[foo]]` 双链                                                                                                                            |
| `mem_tree(path="", max_depth=3)`                              | 查看目录树概览                                                                                                                                                                                                          |

同时暴露 MCP Resource：`memory://index`（根目录实时视图）与服务端 `instructions`。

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

| 参数                      | 环境变量                           | 默认值               | 说明                                       |
| ------------------------- | ---------------------------------- | -------------------- | ------------------------------------------ |
| `--root`                  | `MEM_MCP_ROOT`                     | 必填                 | 记忆库根目录路径                           |
| `--no-strict-naming`      | `MEM_MCP_STRICT_NAMING=false`      | 开启校验             | 关闭新建文件的小写驼峰命名校验             |
| `--no-strict-frontmatter` | `MEM_MCP_STRICT_FRONTMATTER=false` | 开启校验             | 关闭新建文件必须带 YAML frontmatter 的校验 |
| `--max-index-entries`     | `MEM_MCP_MAX_INDEX_ENTRIES`        | `100`                | 目录实时索引默认最多展示条数               |
| `--max-backlinks`         | `MEM_MCP_MAX_BACKLINKS`            | `20`                 | `mem_read` 末尾默认最多附带的反向链接条数  |
| `--transport`             | `MEM_MCP_TRANSPORT`                | `stdio`              | `stdio` / `sse` / `streamable-http`        |
| `--host` / `--port`       | `MEM_MCP_HOST` / `MEM_MCP_PORT`    | `127.0.0.1` / `8765` | HTTP/SSE 绑定地址与端口                    |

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
- 当单个笔记变得庞大、需要拆分出子条目时，调用 `mem_promote` 将其升级为目录。
```
