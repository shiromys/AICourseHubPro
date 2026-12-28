// Used only by the build (vite-plugins/prerender.js), never by the browser.
// Turns the real home page into HTML, so the first thing a visitor sees is the home page itself
// and React then takes over without anything on screen changing.
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { StaticRouter } from 'react-router-dom';
import Home from './pages/Home';

export function renderHome(courses) {
  return renderToStaticMarkup(
    <StaticRouter location="/">
      <Home initialCourses={courses} />
    </StaticRouter>
  );
}
