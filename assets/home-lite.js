// Static pages: just the footer status.
import { loadCatalog } from "./common.js";
import { probeBossOS } from "./site.js";
loadCatalog().then(probeBossOS).catch(() => {});
