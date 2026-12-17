"use client";

import SwaggerUI from "swagger-ui-react";
import "swagger-ui-react/swagger-ui.css";
import { useSpec2RunStore } from "@/lib/store";

export default function SwaggerTab() {
  const spec = useSpec2RunStore((s) => s.spec);
  if (!spec) return null;

  return (
    <div className="spec2run-swagger h-full overflow-y-auto bg-canvas text-ink-dim">
      {/* Try-it-out stays off: the spec may be imported or model-drafted,
          and its nested servers/securitySchemes would otherwise choose
          where Execute sends requests (and any token typed into
          Authorize). There is no legitimate target today: nothing boots
          a sandbox from the studio yet. */}
      <SwaggerUI
        spec={spec}
        docExpansion="list"
        defaultModelsExpandDepth={1}
        supportedSubmitMethods={[]}
      />
    </div>
  );
}
