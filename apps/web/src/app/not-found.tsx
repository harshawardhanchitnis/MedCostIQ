import Link from "next/link";

export default function NotFound() {
  return (
    <div className="max-w-xl py-16">
      <p className="fig-tight text-[5rem] font-[720] leading-none text-muted">404</p>
      <h1 className="mt-4 text-[2rem] font-[680]">There&apos;s no page at this address</h1>
      <p className="mt-2 text-[17px] text-ink-2">It may have moved, or the link may have a typo. The estimate is a good place to start.</p>
      <Link href="/estimator" className="mt-6 inline-flex h-10 items-center rounded-control bg-ink px-4 font-semibold text-on-ink hover:bg-ink-2">
        Go to the estimate
      </Link>
    </div>
  );
}
