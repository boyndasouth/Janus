import { Stamp } from "@/components/ui/Stamp";
import { FILE, STAMPS } from "@/lib/copy/inspection";

/**
 * The Certificate of Occupancy on every inspector's file, in every state: always stamped
 * "Withheld — pending human inspection", never issued, whatever the score or the number of
 * referrals. `referred` is null while the file is pending or could not be loaded.
 */
export function CertificateWithheld({ referred }: { referred: number | null }) {
  return (
    <section aria-labelledby="certificate-heading" className="border-2 border-ink bg-field p-4 sm:p-5">
      <h3 id="certificate-heading" className="font-display text-lg font-extrabold tracking-wide uppercase">
        {FILE.certificate}
      </h3>
      <p className="mt-3">
        <Stamp ink="red" size="lg">
          {STAMPS.withheld}
        </Stamp>
      </p>
      <p className="mt-4 max-w-3xl">
        <span className="font-semibold">{FILE.withheldBecause}: </span>
        {referred !== null && <>{FILE.referred(referred)} </>}
        {FILE.standingRule}
      </p>
    </section>
  );
}
