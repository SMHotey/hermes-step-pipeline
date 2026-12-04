fetch("/healthz")
  .then((response) => response.json())
  .then((data) => {
    document.getElementById("status").textContent = data.status;
  })
  .catch(() => {
    document.getElementById("status").textContent = "нет связи";
  });
