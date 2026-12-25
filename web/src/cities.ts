// The cities the sun's times can be measured from (Appearance > Sky). A small bundled table: no network, no location API; the learner picks one.
// Erasable TypeScript only: node --test runs this file as is. Names are the cities' own English names.
export type City = { id: string; name: string; lat: number; lon: number; india?: true };

export const CITIES: City[] = [
  { id: 'delhi', name: 'Delhi', lat: 28.61, lon: 77.21, india: true },
  { id: 'mumbai', name: 'Mumbai', lat: 19.08, lon: 72.88, india: true },
  { id: 'kolkata', name: 'Kolkata', lat: 22.57, lon: 88.36, india: true },
  { id: 'chennai', name: 'Chennai', lat: 13.08, lon: 80.27, india: true },
  { id: 'bengaluru', name: 'Bengaluru', lat: 12.97, lon: 77.59, india: true },
  { id: 'hyderabad', name: 'Hyderabad', lat: 17.39, lon: 78.49, india: true },
  { id: 'kochi', name: 'Kochi', lat: 9.93, lon: 76.27, india: true },
  { id: 'thiruvananthapuram', name: 'Thiruvananthapuram', lat: 8.52, lon: 76.94, india: true },
  { id: 'kozhikode', name: 'Kozhikode', lat: 11.26, lon: 75.78, india: true },
  { id: 'coimbatore', name: 'Coimbatore', lat: 11.02, lon: 76.96, india: true },
  { id: 'pune', name: 'Pune', lat: 18.52, lon: 73.86, india: true },
  { id: 'ahmedabad', name: 'Ahmedabad', lat: 23.02, lon: 72.57, india: true },
  { id: 'jaipur', name: 'Jaipur', lat: 26.91, lon: 75.79, india: true },
  { id: 'lucknow', name: 'Lucknow', lat: 26.85, lon: 80.95, india: true },
  { id: 'chandigarh', name: 'Chandigarh', lat: 30.73, lon: 76.78, india: true },
  { id: 'srinagar', name: 'Srinagar', lat: 34.08, lon: 74.8, india: true },
  { id: 'bhopal', name: 'Bhopal', lat: 23.26, lon: 77.41, india: true },
  { id: 'nagpur', name: 'Nagpur', lat: 21.15, lon: 79.09, india: true },
  { id: 'patna', name: 'Patna', lat: 25.59, lon: 85.14, india: true },
  { id: 'bhubaneswar', name: 'Bhubaneswar', lat: 20.3, lon: 85.82, india: true },
  { id: 'visakhapatnam', name: 'Visakhapatnam', lat: 17.69, lon: 83.22, india: true },
  { id: 'guwahati', name: 'Guwahati', lat: 26.14, lon: 91.74, india: true },
  { id: 'panaji', name: 'Panaji', lat: 15.5, lon: 73.83, india: true },
  { id: 'karachi', name: 'Karachi', lat: 24.86, lon: 67.01 },
  { id: 'dhaka', name: 'Dhaka', lat: 23.81, lon: 90.41 },
  { id: 'kathmandu', name: 'Kathmandu', lat: 27.72, lon: 85.32 },
  { id: 'colombo', name: 'Colombo', lat: 6.93, lon: 79.86 },
  { id: 'dubai', name: 'Dubai', lat: 25.2, lon: 55.27 },
  { id: 'singapore', name: 'Singapore', lat: 1.35, lon: 103.82 },
  { id: 'kuala-lumpur', name: 'Kuala Lumpur', lat: 3.14, lon: 101.69 },
  { id: 'jakarta', name: 'Jakarta', lat: -6.21, lon: 106.85 },
  { id: 'bangkok', name: 'Bangkok', lat: 13.76, lon: 100.5 },
  { id: 'manila', name: 'Manila', lat: 14.6, lon: 120.98 },
  { id: 'hong-kong', name: 'Hong Kong', lat: 22.32, lon: 114.17 },
  { id: 'beijing', name: 'Beijing', lat: 39.9, lon: 116.41 },
  { id: 'shanghai', name: 'Shanghai', lat: 31.23, lon: 121.47 },
  { id: 'seoul', name: 'Seoul', lat: 37.57, lon: 126.98 },
  { id: 'tokyo', name: 'Tokyo', lat: 35.68, lon: 139.69 },
  { id: 'sydney', name: 'Sydney', lat: -33.87, lon: 151.21 },
  { id: 'auckland', name: 'Auckland', lat: -36.85, lon: 174.76 },
  { id: 'cairo', name: 'Cairo', lat: 30.04, lon: 31.24 },
  { id: 'lagos', name: 'Lagos', lat: 6.52, lon: 3.38 },
  { id: 'nairobi', name: 'Nairobi', lat: -1.29, lon: 36.82 },
  { id: 'johannesburg', name: 'Johannesburg', lat: -26.2, lon: 28.05 },
  { id: 'istanbul', name: 'Istanbul', lat: 41.01, lon: 28.98 },
  { id: 'moscow', name: 'Moscow', lat: 55.76, lon: 37.62 },
  { id: 'london', name: 'London', lat: 51.51, lon: -0.13 },
  { id: 'dublin', name: 'Dublin', lat: 53.35, lon: -6.26 },
  { id: 'paris', name: 'Paris', lat: 48.86, lon: 2.35 },
  { id: 'berlin', name: 'Berlin', lat: 52.52, lon: 13.4 },
  { id: 'madrid', name: 'Madrid', lat: 40.42, lon: -3.7 },
  { id: 'rome', name: 'Rome', lat: 41.9, lon: 12.5 },
  { id: 'new-york', name: 'New York', lat: 40.71, lon: -74.01 },
  { id: 'toronto', name: 'Toronto', lat: 43.65, lon: -79.38 },
  { id: 'chicago', name: 'Chicago', lat: 41.88, lon: -87.63 },
  { id: 'denver', name: 'Denver', lat: 39.74, lon: -104.99 },
  { id: 'los-angeles', name: 'Los Angeles', lat: 34.05, lon: -118.24 },
  { id: 'mexico-city', name: 'Mexico City', lat: 19.43, lon: -99.13 },
  { id: 'sao-paulo', name: 'Sao Paulo', lat: -23.55, lon: -46.63 },
  { id: 'buenos-aires', name: 'Buenos Aires', lat: -34.6, lon: -58.38 },
];

/** The id of a city, or '' (no city: the time zone's main city is used). */
export const CITY_IDS: string[] = CITIES.map((c) => c.id);

/** Where the sun is measured from for a city id (lat, lon in degrees, east positive), or undefined for '' and an id that is not in the table. */
export function cityPlace(id: string): [number, number] | undefined {
  const c = CITIES.find((x) => x.id === id);
  return c ? [c.lat, c.lon] : undefined;
}
