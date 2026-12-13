---
aliases: root
description: 我的记忆
---
所有记忆都由我自己书写。

## 回忆

浏览目录用 `mem_read("<目录>")`；已知群号、用户 ID、昵称或梗名时优先用 `mem_search`。

## 结构

1. 当一个 `.md` 的内容多到有必要拆分检索时，用 `mem_move("原名.md", "原名/INDEX.md")` 将其升级为目录；改名、挪分类同样使用 `mem_move`，双链会自动更新。
2. 每个目录的个 `INDEX.md` 写目录级背景概述与规则，MCP 会根据每个 `.md` 与子目录 `INDEX.md` 的 YAML frontmatter 自动生成索引。
3. 每篇记忆，包括 `INDEX.md`必须在开头包含 YAML frontmatter，维护 `aliases`与 `description`；若值中包含`: `，用双引号包裹：
   ```yaml
   ---
   aliases:
     - 名称或昵称
     - "id: 31415926"
   description: 一句话概括该条目
   ---
   ```
4. 用 `[[relativeLink|display]]` 引用相关记忆
5. 我倾向用 `mem_patch` 局部修改，避免整文件覆写丢失旧记忆。
6. `.md` 与目录名使用小写驼峰英文名，仅 `INDEX.md` 例外。

## 更新

积极更新记忆以贴合当下事实。更新一篇记忆时顺手检查并更新其相关的记忆。

多多合并碎片提炼见解。不要只囤积条目。若发现记忆的任何部分陈旧或出错，当场修复。

高阶结论覆盖旧记录后，当场清理；记录若有案例价值则下沉为结论的子佐证，无独立价值则用 `mem_delete` 果断删除（合并两篇重复记忆时用 `mem_delete(旧路径, redirect_to=新路径)` 自动重定向双链）。

同一条事实只记在最归属的记忆中，其它记忆仅引用，Backlinks会自动追溯。