// Copied into the image build after renaming the original Next.js config.
import base from "./next.base.config";

export default { ...base, output: "standalone" as const };
