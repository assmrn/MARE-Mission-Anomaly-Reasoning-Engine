export interface BaseMapProvider {
  name: string;
  url: string;
  attribution: string;
}

export const streetMapProvider: BaseMapProvider = {
  name: "Street View",
  url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
  attribution: "&copy; OpenStreetMap contributors",
};

export const satelliteMapProvider: BaseMapProvider = {
  name: "Satellite View",
  url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
  attribution:
    "Tiles &copy; Esri &mdash; Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community",
};

export const terrainMapProvider: BaseMapProvider = {
  name: "Terrain View",
  url: "https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
  attribution: "&copy; OpenTopoMap contributors",
};
