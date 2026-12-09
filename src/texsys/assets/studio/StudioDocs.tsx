import React, { useEffect, useMemo, useState } from "react";
import { getLocale, t } from "./i18n";
import { STUDIO_DOCS_TOPICS, type DocsTopicId } from "./studio-docs-data";
import { Icon } from "./ui";
import "./studio-docs.css";

export function StudioDocs({
  topicId,
  onSelectTopic,
}: {
  topicId: DocsTopicId;
  onSelectTopic?: (id: DocsTopicId) => void;
}) {
  const [selectedId, setSelectedId] = useState<DocsTopicId>(topicId);
  const [query, setQuery] = useState("");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const locale = getLocale() === "en" ? "en" : "zh";

  useEffect(() => {
    setSelectedId(topicId);
  }, [topicId]);

  const select = (id: DocsTopicId) => {
    setSelectedId(id);
    onSelectTopic?.(id);
  };

  const filteredTopics = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return STUDIO_DOCS_TOPICS;
    return STUDIO_DOCS_TOPICS.filter((item) => {
      const doc = item[locale];
      const haystack = [
        doc.category,
        doc.name,
        doc.lead,
        ...doc.blocks.flatMap((b) => [
          b.sectionName,
          ...b.paragraphs,
          ...(b.bullets ?? []),
          b.code ?? "",
        ]),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [locale, query]);

  const groupedTopics = useMemo(() => {
    const groups = new Map<string, typeof filteredTopics>();
    for (const item of filteredTopics) {
      const cat = item[locale].category;
      const list = groups.get(cat) ?? [];
      list.push(item);
      groups.set(cat, list);
    }
    return [...groups.entries()];
  }, [filteredTopics, locale]);

  const currentIndex = STUDIO_DOCS_TOPICS.findIndex((item) => item.id === selectedId);
  const activeTopic = STUDIO_DOCS_TOPICS[currentIndex >= 0 ? currentIndex : 0];
  const article = activeTopic[locale];
  const prevTopic = currentIndex > 0 ? STUDIO_DOCS_TOPICS[currentIndex - 1] : undefined;
  const nextTopic =
    currentIndex >= 0 && currentIndex < STUDIO_DOCS_TOPICS.length - 1
      ? STUDIO_DOCS_TOPICS[currentIndex + 1]
      : undefined;

  const copyCode = async (key: string, code: string) => {
    try {
      await navigator.clipboard?.writeText(code);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((current) => (current === key ? null : current)), 1500);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  return (
    <div className="studio-docs" role="tabpanel" aria-label={t("Tex Studio 文档")}>
      <aside className="studio-docs-nav" aria-label={t("文档目录")}>
        <div className="studio-docs-nav-header">
          <div className="studio-docs-brand">
            <Icon name="library" size={16} />
            <span>{t("Tex Studio 文档")}</span>
          </div>
          <div className="studio-docs-search">
            <Icon name="search" size={13} />
            <input
              type="search"
              aria-label={t("搜索文档")}
              placeholder={t("搜索文档")}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>
        </div>
        <div className="studio-docs-nav-list">
          {groupedTopics.length > 0 ? (
            groupedTopics.map(([category, items]) => (
              <div className="studio-docs-group" key={category}>
                <div className="studio-docs-group-title">{category}</div>
                {items.map((item) => {
                  const isActive = item.id === activeTopic.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={isActive ? "studio-docs-nav-item active" : "studio-docs-nav-item"}
                      aria-current={isActive ? "page" : undefined}
                      onClick={() => select(item.id)}
                    >
                      <Icon name={item.icon} size={14} />
                      <span>{item[locale].name}</span>
                    </button>
                  );
                })}
              </div>
            ))
          ) : (
            <p className="core-hint">{t("没有匹配的文档章节。")}</p>
          )}
        </div>
      </aside>
      <article className="studio-docs-article">
        <div className="studio-docs-article-inner">
          <div className="studio-docs-breadcrumb">
            <span>{t("文档")}</span>
            <span>/</span>
            <span>{article.category}</span>
          </div>
          <h1>{article.name}</h1>
          <p className="studio-docs-lead">{article.lead}</p>
          {article.blocks.map((block, index) => {
            const codeKey = `${activeTopic.id}-${index}`;
            return (
              <section className="studio-docs-section" key={block.sectionName}>
                <h2>{block.sectionName}</h2>
                {block.paragraphs.map((paragraph, pIndex) => (
                  <p key={pIndex}>{paragraph}</p>
                ))}
                {block.bullets && (
                  <ul>
                    {block.bullets.map((bullet, bIndex) => (
                      <li key={bIndex}>{bullet}</li>
                    ))}
                  </ul>
                )}
                {block.code && (
                  <div className="studio-docs-code">
                    <pre>
                      <code>{block.code}</code>
                    </pre>
                    <button
                      type="button"
                      className="studio-docs-copy"
                      onClick={() => void copyCode(codeKey, block.code!)}
                    >
                      {t(copiedKey === codeKey ? "已复制" : "复制")}
                    </button>
                  </div>
                )}
                {block.note && <div className="studio-docs-note">{block.note}</div>}
              </section>
            );
          })}
          <nav className="studio-docs-pager" aria-label={t("文档翻页")}>
            {prevTopic && (
              <button type="button" onClick={() => select(prevTopic.id)}>
                <Icon name="back" size={13} />
                <span>{prevTopic[locale].name}</span>
              </button>
            )}
            {nextTopic && (
              <button type="button" className="next" onClick={() => select(nextTopic.id)}>
                <span>{nextTopic[locale].name}</span>
                <Icon name="forward" size={13} />
              </button>
            )}
          </nav>
        </div>
      </article>
    </div>
  );
}

export function CloneRepositoryDialog({
  onClone,
  onClose,
}: {
  onClone: (url: string) => Promise<{ canceled: boolean; path?: string } | void>;
  onClose: () => void;
}) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  return (
    <div className="core-dialog-backdrop">
      <form
        className="core-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={t("克隆仓库")}
        onKeyDown={(event) => {
          if (event.key === "Escape" && !busy) onClose();
        }}
        onSubmit={async (event) => {
          event.preventDefault();
          const trimmed = url.trim();
          if (!trimmed || busy) return;
          setBusy(true);
          setError("");
          try {
            const result = await onClone(trimmed);
            if (!result || !result.canceled) onClose();
          } catch (failure) {
            setError(failure instanceof Error ? failure.message : String(failure));
          } finally {
            setBusy(false);
          }
        }}
      >
        <strong>{t("克隆仓库")}</strong>
        <label>
          {t("Git 仓库 URL")}
          <input
            autoFocus
            required
            placeholder="https://github.com/org/repo.git"
            value={url}
            disabled={busy}
            onChange={(event) => setUrl(event.target.value)}
          />
        </label>
        <p>{t("输入远程仓库地址后，将提示选择本地目录并在克隆完成后自动打开。")}</p>
        {error && (
          <p className="clone-repo-error" role="alert">
            {error}
          </p>
        )}
        <div className="core-dialog-actions">
          <button type="button" disabled={busy} onClick={onClose}>
            {t("取消")}
          </button>
          <button type="submit" className="core-primary" disabled={busy || !url.trim()}>
            {t(busy ? "正在克隆…" : "选择目标目录并克隆")}
          </button>
        </div>
      </form>
    </div>
  );
}
