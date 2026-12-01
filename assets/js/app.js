import {searchByText,searchByCoordinates} from "./api.js";
import {initSearch,setBusy,renderResults,showError,showMessage} from "./search.js";
import {initLocation} from "./location.js";
async function runSearch(operation){setBusy(true);try{renderResults(await operation());}catch(error){showError(error instanceof Error?error.message:"Ocorreu um erro inesperado. Tente novamente.");}finally{setBusy(false);}}
initSearch(query=>runSearch(()=>searchByText(query)));
initLocation((lat,lon)=>runSearch(()=>searchByCoordinates(lat,lon)),showMessage);
