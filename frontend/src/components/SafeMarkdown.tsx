// Remote model cards are untrusted. No raw HTML, no remote images, https links only.
import ReactMarkdown, { type Components } from 'react-markdown';

const components: Components = {
  img: ({ alt }) => <span className="img-placeholder">[image{alt ? `: ${alt}` : ''} not loaded]</span>,
  a: ({ href, children }) => {
    const safe = typeof href === 'string' && /^https:\/\//i.test(href);
    if (!safe) return <span>{children}</span>;
    return (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow" referrerPolicy="no-referrer">
        {children}
      </a>
    );
  },
};

export function SafeMarkdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown skipHtml components={components} urlTransform={(url) => (/^https:\/\//i.test(url) ? url : '')}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
