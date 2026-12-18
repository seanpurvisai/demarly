import Link from "next/link";

import { BrandMark } from "@/components/shell/brand";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";

export default function NotFound() {
  return (
    <main className="mx-auto flex min-h-dvh max-w-[760px] flex-col justify-center px-6">
      <BrandMark size={32} title="Demarly" />
      <EmptyState
        title="Nothing at this address"
        description="The page may have moved, or the link was mistyped."
        action={
          <Button variant="primary" render={<Link href="/desk" />} nativeButton={false}>
            Go to the desk
          </Button>
        }
      />
    </main>
  );
}
