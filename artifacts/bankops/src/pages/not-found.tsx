import { Link } from 'wouter';

export default function NotFound() {
  return (
    <div className="mx-auto max-w-md rounded-md border border-border bg-card p-8 text-center">
      <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground">Code 404 · No such route</p>
      <h1 className="mt-2 text-xl font-semibold">This page was returned unprocessed.</h1>
      <p className="mt-1 text-sm text-muted-foreground">The address does not match a queue or case.</p>
      <Link href="/" data-testid="link-home-404" className="mt-4 inline-flex h-9 items-center rounded-md bg-primary px-4 text-sm text-primary-foreground">Back to exception queue</Link>
    </div>
  );
}
