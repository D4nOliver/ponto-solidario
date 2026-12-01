const API_SEARCH_URL = "/api/search";
async function sendSearch(payload) {
  const response = await fetch(API_SEARCH_URL, {method:"POST",headers:{"Content-Type":"application/json","Accept":"application/json"},body:JSON.stringify(payload),credentials:"same-origin"});
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Não foi possível concluir a pesquisa.");
  return data;
}
export const searchByText = query => sendSearch({query});
export const searchByCoordinates = (latitude, longitude) => sendSearch({latitude, longitude});
